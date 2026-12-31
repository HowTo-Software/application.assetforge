#!/usr/bin/env python
"""Generate the API and configuration references (English + Brazilian Portuguese) from the code, so they cannot drift.

    python scripts/docs/generate_reference.py          # writes docs/en/12-api-reference.md, docs/pt-BR/12-api-reference.md,
                                                       #        docs/en/13-configuration.md, docs/pt-BR/13-configuration.md
    python scripts/docs/generate_reference.py --check  # exit 1 when the committed files are out of date (used by the tests)

Needs the repository PYTHONPATH (see pyproject.toml). The API is built against a throw-away SQLite database; nothing is started.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = {
    "en": {
        "api_title": "API reference", "cfg_title": "Configuration reference",
        "api_intro": "Generated from the code by `scripts/docs/generate_reference.py` (do not edit by hand). The interactive version is served by every running server at `/api/docs` (OpenAPI at `/api/openapi.json`). All paths below are under `/api/v1`.",
        "roles": "Access: **public** = no login; **viewer / operator / admin** = minimum role of the logged-in user (viewer ⊂ operator ⊂ admin); **worker** = a worker credential (`Authorization: Bearer <worker token>`); **token** = a short-lived download token (`?token=`, issued after login) or a one-time enrollment token.",
        "method": "Method", "path": "Path", "access": "Access", "summary": "Summary", "tag": "Group",
        "cfg_intro": "Every setting is an environment variable with the prefix `ASSETFORGE_` (or a line in `.env`). Generated from `apps/api/assetforge_api/config.py` by `scripts/docs/generate_reference.py`; do not edit by hand.",
        "var": "Variable", "type": "Type", "default": "Default", "meaning": "Meaning", "none": "(none)", "empty": "(empty)",
    },
    "pt-BR": {
        "api_title": "Referência da API", "cfg_title": "Referência de configuração",
        "api_intro": "Gerada a partir do código por `scripts/docs/generate_reference.py` (não edite à mão). A versão interativa é servida por todo servidor em execução em `/api/docs` (OpenAPI em `/api/openapi.json`). Todos os caminhos abaixo ficam sob `/api/v1`.",
        "roles": "Acesso: **público** = sem login; **viewer / operator / admin** = papel mínimo do usuário logado (viewer ⊂ operator ⊂ admin); **worker** = credencial de worker (`Authorization: Bearer <token do worker>`); **token** = token de download de vida curta (`?token=`, emitido após o login) ou token de registro de uso único.",
        "method": "Método", "path": "Caminho", "access": "Acesso", "summary": "Resumo", "tag": "Grupo",
        "cfg_intro": "Toda configuração é uma variável de ambiente com o prefixo `ASSETFORGE_` (ou uma linha no `.env`). Gerada de `apps/api/assetforge_api/config.py` por `scripts/docs/generate_reference.py`; não edite à mão.",
        "var": "Variável", "type": "Tipo", "default": "Padrão", "meaning": "Significado", "none": "(nenhum)", "empty": "(vazio)",
    },
}
DESCRIPTIONS = {
    "ENV": ("`development`, `production` or `test`. In `production` the server refuses to start without `SECRET_KEY`, and on the first start without `ADMIN_PASSWORD`.", "`development`, `production` ou `test`. Em `production` o servidor se recusa a iniciar sem `SECRET_KEY` e, na primeira inicialização, sem `ADMIN_PASSWORD`."),
    "LOG_LEVEL": ("`DEBUG`, `INFO`, `WARNING` or `ERROR`. `DEBUG` also logs every request; an administrator can switch it on for a while on the Diagnostics page.", "`DEBUG`, `INFO`, `WARNING` ou `ERROR`. `DEBUG` também registra cada requisição; um administrador pode ligá-lo por um tempo na página Diagnóstico."),
    "LOG_JSON": ("Log one JSON object per line instead of text.", "Registra um objeto JSON por linha em vez de texto."),
    "DATABASE_URL": ("SQLAlchemy URL. SQLite for development and tests; SQL Server (`mssql+pyodbc://`) for real use.", "URL do SQLAlchemy. SQLite em desenvolvimento e testes; SQL Server (`mssql+pyodbc://`) em uso real."),
    "STORAGE_ROOT": ("Folder (or volume) where assets, references and uploads are stored.", "Pasta (ou volume) onde ficam assets, referências e envios."),
    "SECRET_KEY": ("Signs the login tokens (JWT). Keep it private; changing it logs everyone out.", "Assina os tokens de login (JWT). Mantenha privada; trocá-la desloga todo mundo."),
    "ADMIN_USERNAME": ("User name of the first administrator, created at startup.", "Nome do primeiro administrador, criado na inicialização."),
    "ADMIN_PASSWORD": ("Password of the first administrator (used only when the user does not exist yet).", "Senha do primeiro administrador (só vale se o usuário ainda não existir)."),
    "ACCESS_TOKEN_MINUTES": ("Lifetime of a login token, in minutes.", "Validade do token de login, em minutos."),
    "DOWNLOAD_TOKEN_SECONDS": ("Lifetime of the short-lived token used by `<img>`, downloads and the 3D viewer.", "Validade do token de vida curta usado por `<img>`, downloads e visualizador 3D."),
    "CORS_ORIGINS": ("Comma-separated origins allowed to call the API from another site. Empty = same origin only.", "Origens (separadas por vírgula) autorizadas a chamar a API de outro site. Vazio = só a mesma origem."),
    "MAX_UPLOAD_MB": ("Largest single file a worker may upload (for example `model.glb`). `0` (default) = no cap: the file is streamed to disk. Set a number only to protect a small disk; larger files are then refused with HTTP 413. Also bounds the total of one reference-image batch (256 MB when 0).", "Maior arquivo que um worker pode enviar (por exemplo `model.glb`). `0` (padrão) = sem limite: o arquivo é gravado em fluxo no disco. Defina um número só para proteger um disco pequeno; arquivos maiores são então recusados com HTTP 413. Também limita o total de um lote de imagens de referência (256 MB quando 0)."),
    "MAX_BATCH_JOBS": ("Largest number of jobs in one batch.", "Maior número de jobs em um lote."),
    "LEASE_SECONDS": ("How long a worker owns a job without renewing it.", "Por quanto tempo um worker é dono de um job sem renová-lo."),
    "HEARTBEAT_SECONDS": ("How often workers report in.", "De quanto em quanto tempo os workers dão sinal de vida."),
    "WORKER_OFFLINE_SECONDS": ("A worker with no heartbeat for this long is shown as offline.", "Um worker sem sinal por esse tempo aparece como offline."),
    "REAPER_INTERVAL_SECONDS": ("How often expired leases are collected and their jobs re-queued.", "De quanto em quanto tempo leases vencidos são recolhidos e seus jobs voltam à fila."),
    "RETRY_BACKOFF_SECONDS": ("Base wait before a failed job is tried again (grows with each attempt).", "Espera-base antes de tentar de novo um job que falhou (cresce a cada tentativa)."),
    "DEFAULT_MAX_ATTEMPTS": ("How many times a job is tried before it is marked as failed.", "Quantas vezes um job é tentado antes de ser marcado como falho."),
    "ENROLLMENT_TOKEN_HOURS": ("Default validity of a one-time worker enrollment token.", "Validade padrão de um token de registro de worker (uso único)."),
    "LOGIN_MAX_FAILURES": ("Failed logins allowed within 5 minutes for the same address and user name; after that the server answers HTTP 429 until the window passes.", "Logins errados permitidos em 5 minutos para o mesmo endereço e usuário; depois disso o servidor responde HTTP 429 até a janela passar."),
    "CPU3D_CORES": ("CPU cores reserved by the scheduler for each CPU image-to-3D job.", "Núcleos de CPU reservados pelo agendador para cada job de imagem-para-3D em CPU."),
    "CPU3D_RAM_MB": ("RAM (MB) reserved for each CPU image-to-3D job.", "RAM (MB) reservada para cada job de imagem-para-3D em CPU."),
    "AI_VRAM_MB": ("VRAM (MB) reserved for each generative (Intel/ComfyUI) job.", "VRAM (MB) reservada para cada job generativo (Intel/ComfyUI)."),
    "MAX_REFERENCE_MB": ("Largest reference image accepted, in MB.", "Maior imagem de referência aceita, em MB."),
    "MAX_ARCHIVE_GB": ("Largest archive accepted by Hank Assets, per file.", "Maior arquivo compactado aceito pelo Hank Assets, por arquivo."),
    "UPLOAD_CHUNK_MB": ("Default part size offered to upload clients.", "Tamanho padrão da parte oferecido aos clientes de envio."),
    "UPLOAD_MAX_CHUNK_MB": ("Largest part the server accepts.", "Maior parte que o servidor aceita."),
    "UPLOAD_SESSION_HOURS": ("Incomplete uploads older than this are deleted.", "Envios incompletos mais antigos que isso são apagados."),
    "IMPORT_MAX_FILES": ("Largest number of members in one archive.", "Maior número de itens em um arquivo compactado."),
    "IMPORT_MAX_UNCOMPRESSED_GB": ("Sum of declared sizes of an archive's members; guards against zip bombs.", "Soma dos tamanhos declarados dos itens de um arquivo; protege contra zip bombs."),
    "IMPORT_WORKERS": ("Threads that extract and validate archives inside the API process.", "Threads que extraem e validam arquivos dentro do processo da API."),
    "IMPORT_NICE": ("Operating-system niceness of those threads (Linux). 19 = lowest priority.", "Prioridade do sistema operacional dessas threads (Linux). 19 = a mais baixa."),
    "CANCEL_GRACE_SECONDS": ("A running job asked to cancel that its worker has not stopped by then is closed by the server.",
                             "Um job em execução com cancelamento pedido que o worker não parou até lá é fechado pelo servidor."),
    "IMPORT_SOURCES": ("Read-only folders to import from, `name=/path` comma separated (a NAS share mounted by `scripts/ops/nas_source.sh`); empty = off.",
                       "Pastas só de leitura para importar, `nome=/caminho` separados por vírgula (um compartilhamento do NAS montado por `scripts/ops/nas_source.sh`); vazio = desligado."),
    "IMPORT_MAX_MESH_MB": ("Mesh files bigger than this in a source folder are skipped.", "Arquivos de malha maiores que isso numa pasta de origem são pulados."),
    "IMPORT_OFFLOAD": ("`auto`: folder-import meshes become `import.mesh` jobs for the CPU workers whenever one that offers it is online; `off`: always converted in the API process.",
                       "`auto`: as malhas da importação de pasta viram jobs `import.mesh` para os workers de CPU sempre que houver um online que ofereça isso; `off`: sempre convertidas no processo da API."),
    "IMPORT_MIN_FREE_GB": ("An import is refused when the storage disk would drop below this free space.", "A importação é recusada se o disco de armazenamento ficaria com menos espaço livre que isso."),
    "BOOTSTRAP_ENROLLMENT_TOKENS": ("Comma-separated one-time enrollment tokens created at startup, so single-machine installs need no manual step.", "Tokens de registro de uso único (separados por vírgula) criados na inicialização, para que instalações em uma máquina não precisem de passo manual."),
    "GPU_MAX_PARALLEL": ("Most jobs that may run at once on ONE GPU worker. The memory admission and a throughput governor (it keeps the level only while measured jobs/hour rise) decide how many really run.", "Máximo de jobs ao mesmo tempo em UM worker de GPU. A admissão por memória e um governador de vazão (mantém o nível só enquanto os jobs/hora medidos sobem) decidem quantos rodam de fato."),
    "LLM_GATEWAY_URL": ("HTS AI Gateway URL (OpenAI protocol), e.g. `http://gateway-host:4000`. With the URL and the key, every AI consultation goes through it; it is the only AI path, so empty = AI off.", "URL do HTS AI Gateway (protocolo OpenAI), por exemplo `http://gateway-host:4000`. Com URL e chave, toda consulta de IA passa por ele; é o único caminho da IA, então vazio = IA desligada."),
    "LLM_GATEWAY_KEY": ("AssetForge's own key on the HTS AI Gateway. Secret: never commit it.", "Chave do AssetForge no HTS AI Gateway. Segredo: nunca no Git."),
    "LLM_GATEWAY_VISION_MODEL": ("AssetForge's alias on the gateway for models that read images.", "Apelido do AssetForge no gateway para os modelos que leem imagens."),
    "LLM_GATEWAY_TEXT_MODEL": ("AssetForge's alias on the gateway for text models.", "Apelido do AssetForge no gateway para os modelos de texto."),
    "LLM_GATEWAY_TIMEOUT_S": ("Time limit of one gateway call, in seconds.", "Tempo limite de uma chamada ao gateway, em segundos."),
    "LLM_GATEWAY_REASONING_TOKENS": ("Tokens added to every answer budget because reasoning models think before answering.", "Tokens somados ao limite de cada resposta, porque modelos de raciocínio pensam antes de responder."),
    "MEMORY_NETWORK": ("Memória IA network where reviews become experience about similar assets, through the gateway above and with its key. Empty = off.", "Rede da Memória IA onde as revisões viram experiência sobre assets parecidos, pelo gateway acima e com a mesma chave. Vazio = desligado."),
    "DASHBOARD_DIR": ("Folder with the built dashboard that the API serves. Empty = API only.", "Pasta com o painel compilado que a API serve. Vazio = só a API."),
}
SECRETS = {"SECRET_KEY", "ADMIN_PASSWORD", "LLM_GATEWAY_KEY", "BOOTSTRAP_ENROLLMENT_TOKENS"}
LABELS = {"en": {"public": "public", "token": "token"}, "pt-BR": {"public": "público", "token": "token"}}
ACCESS_NAMES = {"require_admin": "admin", "require_operator": "operator", "require_viewer": "viewer", "current_worker": "worker", "current_user": "viewer"}
# Routes without a role guard that still need a credential (a short-lived download token in ``?token=`` or a one-time enrollment token).
TOKEN_ROUTES = {"/assets/{asset_id}/files/{path:path}", "/assets/{asset_id}/package", "/references/{ref_id}", "/events", "/worker/register"}
ORDER = {"public": 0, "viewer": 1, "operator": 2, "admin": 3, "worker": 4}


def _access(route) -> str:
    """The strongest guard among the route's dependencies. ``require_*`` are closures, so they are matched by identity, not by name."""
    from assetforge_api import security

    guards = {id(getattr(security, name)): role for name, role in ACCESS_NAMES.items()}
    found: set[str] = set()

    def walk(dependant) -> None:
        for dep in dependant.dependencies:
            role = guards.get(id(dep.call))
            if role:
                found.add(role)
            walk(dep)

    walk(route.dependant)
    return max(found, key=ORDER.get) if found else "public"


def api_rows() -> list[tuple[str, str, str, str, str]]:
    sys.path.insert(0, str(ROOT / "tests" / "integration"))
    from assetforge_api.config import Settings
    from assetforge_api.main import create_app

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        settings = Settings(env="test", database_url=f"sqlite:///{(base / 'x.sqlite3').as_posix()}", storage_root=base / "storage",
                            secret_key="x" * 40, admin_password="x" * 16, _env_file=None)
        app = create_app(settings)
        rows = []

        def routes_of(container):
            for route in container.routes:
                inner = getattr(route, "original_router", None)  # newer FastAPI includes routers lazily
                if inner is not None:
                    yield from routes_of(inner)
                else:
                    yield route

        for route in routes_of(app):
            methods = getattr(route, "methods", None)
            path = getattr(route, "path", "")
            if not methods or not path.startswith("/api/v1") and not path.startswith("/") or not getattr(route, "include_in_schema", True):
                continue
            if path in ("/api/openapi.json", "/api/docs", "/docs/oauth2-redirect") or not hasattr(route, "dependant"):
                continue
            doc = (route.endpoint.__doc__ or "").strip().splitlines()
            summary = (doc[0] if doc else route.name.replace("_", " ")).strip().rstrip(".")
            tag = (route.tags or ["other"])[0]
            for method in sorted(methods - {"HEAD", "OPTIONS"}):
                short = path.removeprefix("/api/v1") or "/"
                access = _access(route)
                rows.append((tag, method, short, "token" if access == "public" and short in TOKEN_ROUTES else access, summary))
    return sorted(rows)


def render_api(lang: str) -> str:
    t = TEXT[lang]
    out = [f"# {t['api_title']}", "", t["api_intro"], "", t["roles"], ""]
    current = None
    for tag, method, path, access, summary in api_rows():
        if tag != current:
            current = tag
            out += ["", f"## {tag}", "", f"| {t['method']} | {t['path']} | {t['access']} | {t['summary']} |", "|---|---|---|---|"]
        out.append(f"| `{method}` | `{path}` | {LABELS[lang].get(access, access)} | {summary.replace('|', '/')} |")
    return "\n".join(out) + "\n"


def config_rows() -> list[tuple[str, str, str, str]]:
    source = (ROOT / "apps/api/assetforge_api/config.py").read_text(encoding="utf-8")
    body = source[source.index("class Settings"):]
    rows, pending = [], []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            pending.append(stripped.lstrip("# ").strip())
            continue
        m = re.match(r"^    ([a-z][a-z0-9_]*): ([^=#]+?)(?: = ([^#]+?))?\s*(?:#\s*(.*))?$", line)
        if m and not line.strip().startswith(("def ", "@")):
            name, typ, default, comment = m.groups()
            note = " ".join([*pending, comment or ""]).strip()
            rows.append((f"ASSETFORGE_{name.upper()}", typ.strip(), (default or "").strip(), note))
        pending = []
    return rows


def render_config(lang: str) -> str:
    t = TEXT[lang]
    out = [f"# {t['cfg_title']}", "", t["cfg_intro"], "", f"| {t['var']} | {t['type']} | {t['default']} | {t['meaning']} |", "|---|---|---|---|"]
    for var, typ, default, note in config_rows():
        key = var.removeprefix("ASSETFORGE_")
        shown = t["empty"] if default in ('""', "''") else (f"`{default}`".replace("|", "\\|") if default else t["none"])
        text = DESCRIPTIONS[key][0 if lang == "en" else 1] if key in DESCRIPTIONS else note
        flag = (" 🔒 *secret*" if lang == "en" else " 🔒 *segredo*") if key in SECRETS else ""
        out.append(f"| `{var}` | `{typ.replace('|', '/')}` | {shown} | {text.replace('|', '/')}{flag} |")
    return "\n".join(out) + "\n"


def targets() -> dict[Path, str]:
    return {
        ROOT / "docs/en/12-api-reference.md": render_api("en"), ROOT / "docs/pt-BR/12-api-reference.md": render_api("pt-BR"),
        ROOT / "docs/en/13-configuration.md": render_config("en"), ROOT / "docs/pt-BR/13-configuration.md": render_config("pt-BR"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = []
    for path, text in targets().items():
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8").replace("\r\n", "\n") != text:
                stale.append(path.relative_to(ROOT).as_posix())
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
            print("wrote", path.relative_to(ROOT).as_posix())
    if stale:
        print("out of date (run scripts/docs/generate_reference.py):", *stale, sep="\n  ")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
