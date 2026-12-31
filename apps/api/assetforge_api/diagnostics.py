"""Verbose function check: every part of the server is really used once and answers with a named pass, warning or failure.

Nothing is assumed from configuration alone and nothing is left behind: files and rows written by a check are removed. ``deep`` also asks the
AI for two short answers (it spends a few tokens). Messages are templates (``{0}``) plus values, so the dashboard can translate them.
"""

from __future__ import annotations

import io
import logging
import time
import uuid
from collections.abc import Callable
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Any

from assetforge_contract import BuildingParams
from assetforge_procedural import generate_building, plan
from PIL import Image
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from . import folder_import, memory
from .ai import gateway
from .db import Base, utcnow
from .models import Event, Job, Worker
from .scheduler import machine_of, worker_online
from .security import create_jwt, decode_jwt
from .services import get_setting

log = logging.getLogger("assetforge.diagnostics")
GIB = 1024**3
AI_OFF = "Gateway não configurado: os recursos de IA estão desligados"


@dataclass
class Result:
    status: str  # pass | warn | fail | skip
    message: str
    values: list[Any] = field(default_factory=list)
    detail: str = ""


def passed(message: str, *values: Any) -> Result:
    return Result("pass", message, list(values))


def warn(message: str, *values: Any) -> Result:
    return Result("warn", message, list(values))


def fail(message: str, *values: Any, detail: str = "") -> Result:
    return Result("fail", message, list(values), detail)


def skip(message: str) -> Result:
    return Result("skip", message)


@dataclass
class Context:
    app: Any
    db: Session
    deep: bool

    @property
    def settings(self):  # noqa: ANN201
        return self.app.state.settings


@dataclass(frozen=True)
class Check:
    id: str
    group: str
    title: str
    run: Callable[[Context], Result]


CHECKS: list[Check] = []


def check(id_: str, group: str, title: str) -> Callable[[Callable[[Context], Result]], Callable[[Context], Result]]:
    def add(fn: Callable[[Context], Result]) -> Callable[[Context], Result]:
        CHECKS.append(Check(id_, group, title, fn))
        return fn

    return add


# ------------------------------------------------------------------------------------------------ server
@check("server.login", "Servidor", "Assinar e validar um login")
def _login(c: Context) -> Result:
    claims = decode_jwt(c.app.state.secret, create_jwt(c.app.state.secret, "diagnostics", "viewer", seconds=30))
    return passed("Login assinado e validado") if claims["sub"] == "diagnostics" else fail("O login validado não é o que foi assinado")


@check("server.dashboard", "Servidor", "Arquivos do painel")
def _dashboard(c: Context) -> Result:
    folder = c.settings.dashboard_dir
    if not folder:
        return skip("Esta API não serve o painel")
    return passed("Painel encontrado") if (folder / "index.html").is_file() else fail("O painel não foi compilado em {0}", str(folder))


# ------------------------------------------------------------------------------------------------ database
@check("database.read", "Banco de dados", "Ler do banco")
def _db_read(c: Context) -> Result:
    started = time.monotonic()
    c.db.execute(text("SELECT 1"))
    ms = round((time.monotonic() - started) * 1000)
    return passed("Respondeu em {0} ms", ms) if ms < 500 else warn("Respondeu, mas devagar: {0} ms", ms)


@check("database.write", "Banco de dados", "Gravar uma linha")
def _db_write(c: Context) -> Result:
    marker = uuid.uuid4().hex
    try:
        c.db.add(Event(type="diagnostics.probe", entity_id=marker))
        c.db.flush()
        saved = c.db.scalar(select(func.count()).select_from(Event).where(Event.entity_id == marker))
    finally:
        c.db.rollback()  # never committed: nobody else sees the row
    return passed("Linha gravada, lida e desfeita") if saved == 1 else fail("A linha gravada não foi encontrada")


@check("database.schema", "Banco de dados", "Tabelas e colunas esperadas")
def _db_schema(c: Context) -> Result:
    found = inspect(c.db.connection())
    tables = set(found.get_table_names())
    missing = []
    for name, table in Base.metadata.tables.items():
        if name not in tables:
            missing.append(name)
            continue
        columns = {col["name"] for col in found.get_columns(name)}
        missing += [f"{name}.{col.name}" for col in table.columns if col.name not in columns]
    return fail("Faltam no banco: {0}", ", ".join(missing)) if missing else passed("{0} tabelas conferidas", len(Base.metadata.tables))


# ------------------------------------------------------------------------------------------------ storage
@check("storage.write", "Armazenamento", "Gravar, ler e apagar um arquivo")
def _storage(c: Context) -> Result:
    probe = c.app.state.storage.root / f".diagnostics-{uuid.uuid4().hex}"
    try:
        probe.write_bytes(b"assetforge")
        same = probe.read_bytes() == b"assetforge"
    finally:
        probe.unlink(missing_ok=True)
    return passed("Arquivo gravado, lido e apagado") if same else fail("O arquivo lido é diferente do gravado")


@check("storage.space", "Armazenamento", "Espaço livre")
def _space(c: Context) -> Result:
    total, free = c.app.state.storage.free_bytes()
    values = (round(free / GIB), round(total / GIB))
    if free < c.settings.import_min_free_gb * GIB:
        return fail("Só {0} de {1} GB livres: importações serão recusadas", *values)
    return warn("Pouco espaço: {0} de {1} GB livres", *values) if free < total * 0.05 else passed("{0} de {1} GB livres", *values)


# ------------------------------------------------------------------------------------------------ queue and workers
@check("queue.recovery", "Fila", "Recuperação de jobs abandonados")
def _reaper(c: Context) -> Result:
    state = c.app.state.reaper
    if not state["running"]:
        return skip("A recuperação automática está desligada neste processo")
    if state["error"]:
        return fail("A última rodada falhou", detail=state["error"])
    late = 3 * c.settings.reaper_interval_seconds + 30
    if state["last_ok"] is None or (utcnow() - state["last_ok"]).total_seconds() > late:
        return fail("A recuperação automática parou de rodar")
    return passed("Rodando a cada {0} s", c.settings.reaper_interval_seconds)


@check("queue.dispatch", "Fila", "Despacho de jobs")
def _dispatch(c: Context) -> Result:
    counts = dict(c.db.execute(select(Job.status, func.count()).where(Job.status.in_(("queued", "running"))).group_by(Job.status)).all())
    values = (counts.get("queued", 0), counts.get("running", 0))
    if get_setting(c.db, "queue_paused", False):
        return warn("A fila está pausada: {0} aguardando, {1} em execução", *values)
    return passed("{0} aguardando, {1} em execução", *values)


@check("queue.leases", "Fila", "Jobs em execução com worker ativo")
def _leases(c: Context) -> Result:
    limit = utcnow() - timedelta(seconds=2 * c.settings.lease_seconds)
    stuck = list(c.db.scalars(select(Job.id).where(Job.status == "running", Job.lease_expires_at < limit).limit(10)))
    return fail("Jobs parados sem worker: {0}", ", ".join(stuck)) if stuck else passed("Nenhum job parado")


@check("queue.placement", "Fila", "Jobs na fila com worker compatível")
def _placement(c: Context) -> Result:
    waiting = c.db.execute(select(Job.job_type, Job.requirements, Job.pinned_worker_id).where(Job.status == "queued").order_by(Job.created_at).limit(1000)).all()
    if not waiting:
        return passed("Fila vazia")
    offers = [(w.id, machine_of(w), set((w.capabilities or {}).get("features", []))) for w in c.db.scalars(select(Worker).where(Worker.state == "enabled"))
              if worker_online(w, c.settings)]

    def placeable(needs: dict[str, Any], pinned: str | None) -> bool:
        """The restrictions that waiting does not lift; free memory and cores are not among them."""
        machines = needs.get("machines")
        return any(set(needs.get("features", [])) <= features and (not machines or machine in machines) and pinned in (None, worker_id)
                   for worker_id, machine, features in offers)

    orphans = sorted({kind for kind, needs, pinned in waiting if not placeable(needs or {}, pinned)})
    return warn("Nenhum worker online atende: {0}", ", ".join(orphans)) if orphans else passed("Todos os tipos na fila têm worker online")


@check("workers.online", "Workers", "Workers habilitados e online")
def _workers(c: Context) -> Result:
    enabled = list(c.db.scalars(select(Worker).where(Worker.state == "enabled")))
    if not enabled:
        return warn("Nenhum worker habilitado: nada será gerado")
    offline = [w.name for w in enabled if not worker_online(w, c.settings)]
    if len(offline) == len(enabled):
        return fail("Todos os workers estão offline: {0}", ", ".join(offline))
    return warn("Offline: {0}", ", ".join(offline)) if offline else passed("{0} online", len(enabled))


# ------------------------------------------------------------------------------------------------ AI
@check("gateway.connection", "HTS AI Gateway", "Conexão, chave e modelos")
def _gateway(c: Context) -> Result:
    s = gateway.status(c.settings)
    if not s["configured"]:
        return skip(AI_OFF)
    if not s["ready"]:
        return fail("O gateway não está pronto", detail=s["reason"])
    return passed("Conectado; {0} e {1} disponíveis", s["vision_model"], s["text_model"])


def _ask(c: Context, prompt: str, images: list[gateway.Image] | None = None) -> Result:
    if not gateway.configured(c.settings):
        return skip(AI_OFF)
    if not c.deep:
        return skip("Só na verificação completa (gasta alguns tokens)")
    reply = gateway.chat(c.settings, "", prompt, images, max_tokens=50)
    return passed("{0} respondeu em {1} s", reply.model, reply.seconds)


@check("gateway.text", "HTS AI Gateway", "Resposta de texto")
def _gateway_text(c: Context) -> Result:
    return _ask(c, "Reply with the single word: ready")


@check("gateway.vision", "HTS AI Gateway", "Leitura de imagem")
def _gateway_vision(c: Context) -> Result:
    out = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 30, 30)).save(out, "PNG")
    return _ask(c, "What colour is this image? One word.", [out.getvalue()])


@check("memory.connection", "Memória IA", "Consultar a experiência das revisões")
def _memory(c: Context) -> Result:
    if not memory.enabled(c.settings):
        return skip("Memória IA desligada neste servidor")
    return passed("Respondeu com {0} experiência(s)", len(memory.query(c.settings, "prop", "trellis2-gguf", timeout=8.0)))


# ------------------------------------------------------------------------------------------------ generation and import
@check("generator.planner", "Geração", "Interpretar uma descrição")
def _planner(c: Context) -> Result:
    params = plan("hospital moderno de cinco andares").params
    understood = params.get("category") == "hospital" and params.get("floors") == 5
    return passed("Descrição interpretada") if understood else fail("A descrição foi interpretada errado", detail=str(params))


@check("generator.geometry", "Geração", "Gerar a geometria de uma casa")
def _geometry(c: Context) -> Result:
    triangles = generate_building(BuildingParams(category="house", seed=1)).mesh.triangle_count
    return passed("Casa gerada com {0} triângulos", triangles) if triangles > 0 else fail("A casa saiu sem geometria")


@check("import.pool", "Importação", "Processo de importação")
def _import_pool(c: Context) -> Result:
    try:
        c.app.state.import_pool.submit(lambda: None).result(timeout=2)
    except FutureTimeout:
        return warn("Ocupado com uma importação em andamento")
    return passed("Livre para importar")


@check("import.sources", "Importação", "Pastas de origem")
def _sources(c: Context) -> Result:
    folders = folder_import.sources(c.settings)
    if not folders:
        return skip("Nenhuma pasta de origem configurada")
    down = [name for name, path in folders.items() if not folder_import.available(path)]
    return fail("Pastas inacessíveis: {0}", ", ".join(down)) if down else passed("{0} pasta(s) acessível(is)", len(folders))


def run(app: Any, *, deep: bool = False) -> dict[str, Any]:
    """Run every check. One that breaks is a failure of that function, never of the page."""
    rows = []
    started = time.monotonic()
    for item in CHECKS:
        t0 = time.monotonic()
        with app.state.db.session() as db:  # one session each: a broken transaction does not reach the next check
            try:
                result = item.run(Context(app, db, deep))
            except gateway.GatewayError as exc:
                result = fail("O gateway não respondeu", detail=str(exc))
            except Exception as exc:  # noqa: BLE001
                log.exception("check crashed", extra={"check": item.id})
                result = fail("A função falhou", detail=f"{type(exc).__name__}: {exc}"[:500])
        ms = round((time.monotonic() - t0) * 1000)
        extra = {"check": item.id, "result": result.status, "ms": ms, **({"err": result.detail} if result.detail else {})}
        log.log(logging.WARNING if result.status == "fail" else logging.INFO, "check", extra=extra)
        rows.append({"id": item.id, "group": item.group, "title": item.title, "ms": ms, **asdict(result)})
    counts = {s: sum(r["status"] == s for r in rows) for s in ("pass", "warn", "fail", "skip")}
    return {"ran_at": utcnow().isoformat(), "ms": round((time.monotonic() - started) * 1000), "deep": deep, "counts": counts, "checks": rows}
