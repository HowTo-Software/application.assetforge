"""Shipments ("remessas"): an uploaded archive of reference images -> asset items -> a queue of 3D reconstruction jobs.

    upload (chunked, see uploads.py) -> POST /shipments -> background: scan, safe in-memory extraction, image validation, grouping into assets,
    duplicate detection, optional reading by the local vision model (category, subject) -> items ``ready`` -> review/choose engines ->
    POST /shipments/{id}/enqueue (or ``auto_enqueue``) -> one batch of ``experimental.reconstruct`` jobs. Placement on machines and their
    CPU/RAM/VRAM limits stay the scheduler's job: this module only creates jobs, it never runs a model.

Engine choice: per shipment (``auto`` or a specific engine), per category through bulk assignment, or per item. ``auto`` uses ENGINE_BY_CATEGORY,
a provisional table from the three Gemini opinions recorded in docs/HANDOFF.md (advice, not a measured ranking); the scheduler then picks the worker.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from assetforge_contract import JobCreate
from assetforge_contract.engines import CATEGORIES, ENGINES, RECONSTRUCT
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..ai import gateway
from ..archives import VIEWS, ArchiveError, Limits, group_images, iter_images, scan_archive
from ..db import utcnow
from ..models import Batch, Shipment, ShipmentItem, UploadSession, User, Worker, new_id
from ..scheduler import cancel_job, machine_of
from ..scheduler.core import MACHINES
from ..security import get_db, require_operator, require_viewer
from ..services import audit, emit_event
from .jobs import create_job
from .references import decode_reference
from .uploads import data_path

log = logging.getLogger("assetforge.shipments")
router = APIRouter(prefix="/shipments", tags=["shipments"])

# Provisional: Gemini opinions on the 3 test models in docs/HANDOFF.md (residential 7.5 TRELLIS.2 vs 3.5 SV; truck 8.5 SV vs 6.5 TRELLIS.2; worker 9.2 SV vs 8.5).
ENGINE_BY_CATEGORY = {"building": "trellis2-gguf", "vehicle": "pixal3d-sv", "npc": "pixal3d-sv", "prop": "trellis2-gguf"}
CATEGORY_FROM_VLM = {"house": "building", "vehicle": "vehicle", "character": "npc", "tree": "prop", "prop": "prop"}
ENGINE_CHOICES = ("auto", *ENGINES)
Machines = list[Literal["4090", "spark"]]  # which GPU machine(s) may render; empty = automatic (the scheduler picks the best free one)
MIB = 1024 * 1024


# ----------------------------------------------------------------------------- engine / job helpers
def effective_engine(shipment: Shipment, item: ShipmentItem) -> str:
    chosen = item.engine or shipment.engine
    if chosen != "auto":
        return chosen
    return ENGINE_BY_CATEGORY.get(item.category or shipment.default_category or "", "trellis2-gguf")


def job_spec_for(shipment: Shipment, item: ShipmentItem, priority: int) -> dict[str, Any]:
    category = item.category or shipment.default_category
    if category not in CATEGORIES:
        category = "prop"  # nothing to choose: an unidentified object is a generic prop for the scheduler
    engine = effective_engine(shipment, item)
    entry = ENGINES[engine]
    missing = [v for v in entry["views"] if v not in item.views]
    if missing:
        raise ValueError(f"o motor {engine} precisa das vistas {', '.join(entry['views'])}; faltam: {', '.join(missing)}")
    resolution = int(shipment.options.get("resolution", 1024))
    if resolution not in entry["resolutions"]:
        resolution = 1024 if 1024 in entry["resolutions"] else entry["resolutions"][0]
    machines = item.machines or shipment.options.get("machines") or []
    return {"name": item.name, "job_type": RECONSTRUCT, "formats": ["glb"], "priority": priority, "tags": ["remessa", shipment.id, *([str(item.analysis["subject"])[:40]] if (item.analysis or {}).get("subject") else [])], "machines": machines,
            "idempotency_key": f"shipment-item:{item.id}",
            "params": {"engine": engine, "category": category, "resolution": resolution,
                       "references": {v: item.views[v] for v in entry["views"]},
                       "polygon_budget": int(shipment.options.get("polygon_budget", 10_000))}}


def enqueue_items(app, db: Session, shipment: Shipment, user_name: str, priority: int) -> dict[str, Any]:
    """Create one batch for the shipment and a job per ready item. Safe to repeat: queued items are skipped and jobs carry an idempotency key."""
    user = db.scalar(select(User).where(User.username == user_name)) or db.scalar(select(User).where(User.role == "admin"))
    batch = db.get(Batch, shipment.batch_id) if shipment.batch_id else None
    if batch is None:
        batch = Batch(name=f"Remessa: {shipment.name}"[:160], spec={"shipment_id": shipment.id}, created_by=user_name)
        db.add(batch)
        db.flush()
        shipment.batch_id = batch.id
    created, failed = 0, []
    items = list(db.scalars(select(ShipmentItem).where(ShipmentItem.shipment_id == shipment.id, ShipmentItem.status == "ready").order_by(ShipmentItem.name)))
    for n, item in enumerate(items, 1):
        try:
            spec = JobCreate.model_validate(job_spec_for(shipment, item, priority))
            job = create_job(db, spec, user, app.state.settings, batch_id=batch.id)
            item.job_id, item.status, item.error = job.id, "queued", ""
            created += 1
        except (ValueError, ValidationError, HTTPException) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            item.error = str(detail)[:400]
            failed.append({"item": item.name, "error": item.error})
        if n % 100 == 0:
            db.commit()
    if created:
        shipment.status = "queued"
    audit(db, user_name, "shipment.enqueue", "shipment", shipment.id, jobs=created, failed=len(failed))
    emit_event(db, "shipment.enqueued", shipment.id, jobs=created)
    db.commit()
    return {"batch_id": batch.id, "jobs_created": created, "not_queued": failed[:200], "not_queued_count": len(failed)}


# ----------------------------------------------------------------------------- local vision model
def vision_services(settings) -> list[str]:
    """The vision AIs in order: the LiteLLM gateway (when configured) and/or the local services."""
    return gateway.vision_backends(settings)


def _ask_service(settings, url: str, png: bytes, task: str, timeout_s: int) -> dict[str, Any]:
    """One request to one vision service; returns the raw result {"answer": ...}. Raises RuntimeError with a readable reason."""
    if url == gateway.BACKEND:
        try:
            return gateway.ask_vision(settings, png, task, timeout_s)
        except gateway.GatewayError as exc:
            raise RuntimeError(str(exc)) from exc
    headers = {"Authorization": f"Bearer {settings.vlm_token}"} if settings.vlm_token else {}
    try:
        if not httpx.get(f"{url}/health", timeout=3).json().get("ready"):
            raise RuntimeError("serviço de visão não está pronto")
        r = httpx.post(f"{url}/describe?task={task}", content=png, headers={"Content-Type": "application/octet-stream", **headers}, timeout=30)
        if r.status_code != 202:
            raise RuntimeError(f"o serviço recusou a imagem ({r.status_code})")
        job_id, deadline = r.json()["id"], time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            j = httpx.get(f"{url}/jobs/{job_id}", headers=headers, timeout=10).json()
            if j["status"] == "succeeded":
                return j["result"]
            if j["status"] == "failed":
                raise RuntimeError(j.get("error") or "a análise falhou")
            time.sleep(1.5)
        raise RuntimeError("tempo esgotado esperando a IA de visão")
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise RuntimeError(f"serviço indisponível ({type(exc).__name__})") from exc


def read_with_local_vlm(settings, png: bytes, size: tuple[int, int] | None, timeout_s: int = 900, backend: int | None = None) -> dict[str, Any]:
    """Identify the object with the vision service: open vocabulary first (``task=identify``); a service that predates it answers with the old
    house schema, so the closed-list reading (``task=analysis``) is the fallback. ``backend`` picks one service by index (None = first that works)."""
    from assetforge_vision.identify import parse_identification
    from assetforge_vision.schema import DescriptionError

    urls = vision_services(settings)
    if not urls:
        raise RuntimeError("nenhuma IA de visão habilitada (ASSETFORGE_LLM_GATEWAY_URL e ASSETFORGE_VLM_URL vazios)")
    if backend is not None:
        if not 0 <= backend < len(urls):
            raise RuntimeError(f"IA de visão {backend} não existe")
        urls = [urls[backend]]
    last = "nenhum serviço respondeu"
    for url in urls:
        try:
            raw = _ask_service(settings, url, png, "identify", timeout_s)
            try:
                ident = parse_identification(raw["answer"])
                return {"valid": True, "open": True, **ident.to_dict(), "model": raw.get("model")}
            except DescriptionError:
                pass  # an older service ignored the task: ask the closed-list reading instead
            from .vision import _describe_result

            res = _describe_result(_ask_service(settings, url, png, "analysis", timeout_s)["answer"], size)
            if res.get("valid"):
                from assetforge_vision.identify import tier_of

                res.update(open=False, kind=res.get("category"), tier=CATEGORY_FROM_VLM.get(res.get("category", "")) or tier_of("", res.get("subject") or ""))
            return res
        except RuntimeError as exc:
            last = str(exc)
    raise RuntimeError(last)


def analyze_png(settings, png: bytes, size: tuple[int, int] | None, attempts: int = 2, backend: int | None = None) -> dict[str, Any]:
    """One extra attempt when the model answers something that fails the strict schema (measured: valid JSON is not guaranteed)."""
    result: dict[str, Any] = {}
    for _ in range(attempts):
        result = read_with_local_vlm(settings, png, size, backend=backend)
        if result.get("valid"):
            break
    return result


# ----------------------------------------------------------------------------- background pipeline
def _low_priority(settings) -> None:
    if settings.import_nice and hasattr(os, "setpriority") and hasattr(os, "PRIO_PROCESS"):
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), settings.import_nice)
        except OSError:
            pass


def _set_progress(db: Session, shipment: Shipment, **values) -> None:
    shipment.progress = {**(shipment.progress or {}), **values}
    db.commit()


def _unique_names(groups, manifest: dict[str, dict[str, str]]) -> dict[str, str]:
    used: set[str] = set()
    out: dict[str, str] = {}
    for g in groups:
        base = (manifest.get(g.key, {}).get("name") or g.key.replace("/", " - "))[:110] or "asset"
        name, n = base, 2
        while name in used:
            name, n = f"{base}-{n}", n + 1
        used.add(name)
        out[g.key] = name
    return out


def run_pipeline(app, shipment_id: str) -> None:
    """Extraction (resumable: groups already turned into items are skipped), analysis and optional auto-enqueue. Runs in a low-priority pool thread."""
    settings = app.state.settings
    _low_priority(settings)
    try:
        with app.state.db.session() as db:
            shipment = db.get(Shipment, shipment_id)
            if shipment is None or shipment.status not in ("extracting", "analyzing"):
                return
            if shipment.status == "extracting":
                _extract(app, db, shipment)
            db.refresh(shipment)
            if shipment.status == "analyzing":
                _analyze(app, db, shipment)
            db.refresh(shipment)
            if shipment.status == "ready" and shipment.options.get("auto_enqueue"):
                enqueue_items(app, db, shipment, shipment.created_by, int(shipment.options.get("priority", 0)))
    except Exception as exc:  # noqa: BLE001 - a crash must leave a readable failed state, never a silent hang
        log.exception("shipment %s failed", shipment_id)
        with app.state.db.session() as db:
            shipment = db.get(Shipment, shipment_id)
            if shipment is not None and shipment.status in ("extracting", "analyzing"):
                shipment.status, shipment.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
                db.commit()


def _extract(app, db: Session, shipment: Shipment) -> None:
    settings = app.state.settings
    storage = app.state.storage
    path = data_path_for(storage.root, shipment.upload_id)
    free = storage.free_bytes()[1]
    if free < int(settings.import_min_free_gb * 1024 * MIB):
        shipment.status, shipment.error = "failed", "pouco espaço livre em disco para importar"
        shipment.progress = {**(shipment.progress or {}), "refused": False}
        db.commit()
        return
    limits = Limits(settings.import_max_files, int(settings.import_max_uncompressed_gb * 1024 * MIB), settings.max_reference_mb * MIB)
    try:
        scan = scan_archive(path, limits)
    except ArchiveError as exc:
        shipment.status, shipment.error = "failed", str(exc)
        shipment.progress = {**(shipment.progress or {}), "refused": True}
        db.commit()
        return
    groups = group_images(scan.images)
    names = _unique_names(groups, scan.manifest)
    existing = {i.name: i for i in db.scalars(select(ShipmentItem).where(ShipmentItem.shipment_id == shipment.id))}
    seen_sha = {i.sha256: i.name for i in existing.values() if i.sha256 and i.status != "rejected"}
    notes = [f"{n}: {why}" for n, why in scan.rejected[:15]]
    progress = {"phase": "extracting", "archive_kind": scan.kind, "members": scan.members, "images": len(scan.images), "ignored": scan.ignored,
                "rejected_members": len(scan.rejected), "assets_total": len(groups), "assets_done": len(existing), "duplicates": 0, "notes": notes}
    _set_progress(db, shipment, **progress)

    refs_dir = storage.root / "references"
    refs_dir.mkdir(exist_ok=True)
    pending: dict[str, dict[str, Any]] = {}  # group key -> {"left": n, "views": {view: ref}, "failed": {view: reason}, "sha": ...}
    owner: dict[str, tuple[Any, str]] = {}  # member -> (group, view)
    for g in groups:
        name = names[g.key]
        if name in existing:
            continue
        for member, reason in g.problems:
            notes.append(f"{g.key}: {member_basename(member)} — {reason}")
        if "front" not in g.views:
            db.add(ShipmentItem(shipment_id=shipment.id, name=name, status="rejected", sources=g.members,
                                error=(g.problems[0][1] if g.problems else "sem vista frontal")))
            continue
        pending[g.key] = {"left": len(g.views), "views": {}, "failed": {}, "group": g, "name": name}
        for view, member in g.views.items():
            owner[member] = (g, view)
    db.commit()

    def finish(key: str) -> None:
        st = pending.pop(key)
        g, name = st["group"], st["name"]
        meta = scan.manifest.get(g.key, {})
        category = meta.get("category", "").lower()
        engine = meta.get("engine", "").lower()
        if "front" not in st["views"]:
            db.add(ShipmentItem(shipment_id=shipment.id, name=name, status="rejected", sources=g.members,
                                error=f"vista frontal inválida: {st['failed'].get('front', 'erro')}"))
            return
        sha = st["sha"]
        status, error = "ready", ""
        if sha in seen_sha:
            status, error = "duplicate", f"imagem frontal idêntica à do item '{seen_sha[sha]}'"
            progress["duplicates"] += 1
        else:
            seen_sha[sha] = name
        if st["failed"]:
            error = "; ".join(f"{v}: {why}" for v, why in st["failed"].items()) + (" | " + error if error else "")
        db.add(ShipmentItem(shipment_id=shipment.id, name=name, status=status, category=category if category in CATEGORIES else "",
                            engine=engine if engine in ENGINES else "", views=st["views"], sources=g.members, sha256=sha, error=error))

    done_since_commit = 0
    for member, data, err in iter_images(path, scan.kind, set(owner), limits.max_member):
        g, view = owner[member]
        st = pending.get(g.key)
        if st is None:
            continue
        if data is None:
            st["failed"][view] = err
        else:
            try:
                png, _ = decode_reference(data, settings.max_reference_mb)
                ref = f"ref_{uuid.uuid4().hex[:12]}"
                tmp = refs_dir / f".{ref}.tmp"
                tmp.write_bytes(png)
                tmp.replace(refs_dir / f"{ref}.png")
                st["views"][view] = ref
                if view == "front":
                    st["sha"] = hashlib.sha256(png).hexdigest()
            except HTTPException as exc:
                st["failed"][view] = str(exc.detail)
        st["left"] -= 1
        if st["left"] == 0:
            finish(g.key)
            progress["assets_done"] += 1
            done_since_commit += 1
            if done_since_commit >= 20:
                progress["notes"] = notes[:30]
                _set_progress(db, shipment, **progress)
                done_since_commit = 0
                db.refresh(shipment)
                if shipment.status == "cancelled":
                    return
    for key in list(pending):  # members that never showed up while reading (should not happen after a clean scan)
        st = pending[key]
        st["failed"].setdefault("front", "membro não encontrado ao ler o arquivo")
        finish(key)
    progress["notes"] = notes[:30]
    progress["phase"] = "extracted"
    if not shipment.options.get("keep_archive") and not pending and shipment.status != "cancelled":
        import shutil

        shutil.rmtree(storage.root / "uploads" / shipment.upload_id, ignore_errors=True)
        upload = db.get(UploadSession, shipment.upload_id)
        if upload is not None:
            upload.status = "deleted"
        progress["archive_deleted"] = True
    analyze = bool(shipment.options.get("analyze", True)) and bool(vision_services(settings))
    shipment.status = "analyzing" if analyze else "ready"
    _set_progress(db, shipment, **progress, analysis=("pendente" if analyze else "não executada (serviço de visão não habilitado ou desligado)"))


def member_basename(member: str) -> str:
    return member.rsplit("/", 1)[-1]


def data_path_for(root: Path, upload_id: str) -> Path:
    return root / "uploads" / upload_id / "data"


def _analyze(app, db: Session, shipment: Shipment) -> None:
    settings = app.state.settings
    refs_dir = app.state.storage.root / "references"
    items = list(db.scalars(select(ShipmentItem).where(ShipmentItem.shipment_id == shipment.id, ShipmentItem.status == "ready").order_by(ShipmentItem.name)))
    todo = [i for i in items if not i.analysis]
    done, failed, note = len(items) - len(todo), 0, ""
    for n, item in enumerate(todo, 1):
        front = refs_dir / f"{item.views.get('front', '')}.png"
        if not front.is_file():
            continue
        try:
            from PIL import Image

            with Image.open(front) as im:
                size = im.size
            res = analyze_png(settings, front.read_bytes(), size, backend=shipment.options.get("vision"))
        except RuntimeError as exc:  # the vision service is down: keep the items usable and say so
            note = f"análise local interrompida: {exc}"
            break
        item.analysis = {k: res.get(k) for k in ("valid", "open", "subject", "subject_pt", "kind", "tier", "description", "colors", "materials", "parts",
                                                 "isolated_object", "confidence", "model", "error")}
        if res.get("valid") and res.get("tier") and not item.category:
            item.category = res["tier"]  # derived automatically: nobody picks it
        elif not res.get("valid"):
            failed += 1
        done += 1
        if n % 10 == 0:
            _set_progress(db, shipment, analysis=f"{done}/{len(items)}")
            db.refresh(shipment)
            if shipment.status == "cancelled":
                return
    shipment.status = "ready"
    _set_progress(db, shipment, analysis=note or f"{done}/{len(items)} lidos pela IA local", analysis_invalid=failed)


# ----------------------------------------------------------------------------- API
def _check_budget(value: int) -> int:
    if value and value < 200:
        raise ValueError("polygon_budget must be 0 (keep the engine mesh) or at least 200 triangles")
    return value


PolygonBudget = Annotated[int, Field(ge=0, le=2_000_000), AfterValidator(_check_budget)]


class ShipmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    upload_id: str = Field(pattern=r"^upl_[0-9a-f]{12}$")
    engine: Literal["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python"] = "auto"
    default_category: Literal["building", "vehicle", "npc", "prop"] | None = None
    analyze: bool = True
    vision: int | None = Field(default=None, ge=0, le=9)  # which vision AI reads the images (index in GET /shipments/vision); None = first that works
    auto_enqueue: bool = False
    machines: Machines = Field(default_factory=list, max_length=2)
    keep_archive: bool = False  # by default the uploaded archive is deleted once every image has been imported (saves up to 5 GB per shipment)
    resolution: Literal[512, 1024, 1536] = 1024
    polygon_budget: PolygonBudget = 10_000  # triangles of each delivered model; 0 = keep the engine's dense mesh
    priority: int = Field(default=0, ge=-100, le=100)


class ShipmentPatch(BaseModel):
    polygon_budget: PolygonBudget | None = None
    machines: Machines | None = Field(default=None, max_length=2)
    engine: Literal["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python"] | None = None
    default_category: Literal["building", "vehicle", "npc", "prop"] | None = None


class ItemPatch(BaseModel):
    machines: Machines | None = Field(default=None, max_length=2)  # [] = follow the shipment
    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: Literal["building", "vehicle", "npc", "prop"] | None = None
    engine: Literal["", "auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python"] | None = None
    excluded: bool | None = None
    subject: str | None = Field(default=None, max_length=100)  # corrects what the AI called it
    description: str | None = Field(default=None, max_length=900)


class ReanalyzeIn(BaseModel):
    vision: int | None = Field(default=None, ge=0, le=9)
    only_unreadable: bool = False  # True: read again only the items the AI could not read before


class BulkAssign(BaseModel):
    """Set the engine and/or category on every item matching the filters (e.g. all 'vehicle' items -> pixal3d-sv)."""

    where_category: Literal["building", "vehicle", "npc", "prop", "none"] | None = None
    where_status: Literal["ready", "duplicate", "rejected", "excluded"] | None = "ready"
    set_engine: Literal["", "auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python"] | None = None
    set_category: Literal["building", "vehicle", "npc", "prop"] | None = None
    set_machines: Machines | None = Field(default=None, max_length=2)


class EnqueueIn(BaseModel):
    priority: int = Field(default=0, ge=-100, le=100)


def shipment_out(db: Session, s: Shipment) -> dict[str, Any]:
    counts = dict(db.execute(select(ShipmentItem.status, func.count()).where(ShipmentItem.shipment_id == s.id).group_by(ShipmentItem.status)).all())
    by_category = dict(db.execute(select(ShipmentItem.category, func.count()).where(ShipmentItem.shipment_id == s.id, ShipmentItem.status == "ready").group_by(ShipmentItem.category)).all())
    out = {"id": s.id, "name": s.name, "upload_id": s.upload_id, "status": s.status, "engine": s.engine, "default_category": s.default_category or None,
           "options": s.options, "progress": s.progress, "error": s.error or None, "batch_id": s.batch_id, "created_by": s.created_by,
           "created_at": s.created_at.isoformat() if s.created_at else None, "item_counts": counts, "ready_by_category": {k or "indefinida": v for k, v in by_category.items()}}
    if s.batch_id:
        from .jobs import batch_out

        batch = db.get(Batch, s.batch_id)
        if batch:
            out["batch"] = batch_out(db, batch)
    return out


def item_out(i: ShipmentItem, s: Shipment) -> dict[str, Any]:
    return {"id": i.id, "name": i.name, "status": i.status, "category": i.category or None, "engine": i.engine or None, "machines": i.machines or [],
            "effective_engine": effective_engine(s, i) if i.status == "ready" else None, "views": sorted(i.views), "sources": i.sources, "analysis": i.analysis or None,
            "error": i.error or None, "job_id": i.job_id, "front_reference": i.views.get("front")}


def get_shipment(db: Session, shipment_id: str) -> Shipment:
    s = db.get(Shipment, shipment_id)
    if s is None:
        raise HTTPException(404, "shipment not found")
    return s


@router.get("/engines", dependencies=[Depends(require_viewer)])
def engines(db: Session = Depends(get_db)) -> dict[str, Any]:
    workers = list(db.scalars(select(Worker).where(Worker.state == "enabled")))
    options = [{"id": "auto", "label": "Automático (melhor por categoria)", "views": ["front"], "by_category": ENGINE_BY_CATEGORY,
                "note": "tabela provisória baseada em 3 pareceres do Gemini; o agendador escolhe o worker livre"}]
    for key, entry in ENGINES.items():
        options.append({"id": key, **entry, "workers": sum(1 for w in workers if f"engine.{key}" in (w.capabilities or {}).get("features", [])),
                        "experimental": True, "commercial_status": "pending"})
    online = [w for w in workers if w.kind == "nvidia"]
    machines = {m: sum(1 for w in online if machine_of(w) == m) for m in MACHINES}
    return {"items": options, "categories": list(CATEGORIES), "machines": machines}


@router.get("/vision", dependencies=[Depends(require_viewer)])
def vision_models(request: Request) -> dict[str, Any]:
    """The vision AIs that can read the images (ASSETFORGE_VLM_URL lists them: GPU first, CPU as fallback)."""
    settings = request.app.state.settings
    out = []
    for i, url in enumerate(vision_services(settings)):
        if url == gateway.BACKEND:
            g = gateway.status(settings)
            out.append({"index": i, "ready": bool(g["ready"]), "model": g.get("vision_model"), "device": "gateway", "pending": 0})
            continue
        try:
            h = httpx.get(f"{url}/health", timeout=3).json()
            out.append({"index": i, "ready": bool(h.get("ready")), "model": h.get("model"), "device": h.get("device", "cpu"), "pending": h.get("pending", 0)})
        except (httpx.HTTPError, ValueError):
            out.append({"index": i, "ready": False, "model": None, "device": None, "pending": 0})
    return {"enabled": bool(out), "items": out}


@router.post("", status_code=202)
def create_shipment(body: ShipmentCreate, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    upload = db.get(UploadSession, body.upload_id)
    if upload is None:
        raise HTTPException(404, "upload not found")
    if upload.status != "complete":
        raise HTTPException(409, "finish the upload first (POST /uploads/{id}/complete)")
    if db.scalar(select(Shipment.id).where(Shipment.upload_id == upload.id, Shipment.status.in_(("extracting", "analyzing")))):
        raise HTTPException(409, "this archive is already being processed")
    s = Shipment(id=new_id("shp_"), name=body.name, upload_id=upload.id, engine=body.engine, default_category=body.default_category or "", created_by=user.username,
                 options={"analyze": body.analyze, "auto_enqueue": body.auto_enqueue, "keep_archive": body.keep_archive,
                          "machines": sorted(set(body.machines)), "resolution": body.resolution, "priority": body.priority,
                          "polygon_budget": body.polygon_budget,
                          "vision": body.vision},
                 progress={"phase": "queued"})
    db.add(s)
    audit(db, user.username, "shipment.create", "shipment", s.id, upload=upload.id, filename=upload.filename)
    db.commit()
    request.app.state.import_pool.submit(run_pipeline, request.app, s.id)
    return shipment_out(db, s)


@router.get("", dependencies=[Depends(require_viewer)])
def list_shipments(db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    return [shipment_out(db, s) for s in db.scalars(select(Shipment).order_by(Shipment.created_at.desc()).limit(limit))]


@router.get("/{shipment_id}", dependencies=[Depends(require_viewer)])
def get_shipment_detail(shipment_id: str, db: Session = Depends(get_db), status: str | None = None, category: str | None = None,
                        limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)) -> dict:
    s = get_shipment(db, shipment_id)
    q = select(ShipmentItem).where(ShipmentItem.shipment_id == s.id)
    if status:
        q = q.where(ShipmentItem.status == status)
    if category:
        q = q.where(ShipmentItem.category == ("" if category == "none" else category))
    items = list(db.scalars(q.order_by(ShipmentItem.name).limit(limit).offset(offset)))
    return shipment_out(db, s) | {"items": [item_out(i, s) for i in items]}


@router.patch("/{shipment_id}")
def patch_shipment(shipment_id: str, body: ShipmentPatch, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    if body.engine is not None:
        s.engine = body.engine
    if body.default_category is not None:
        s.default_category = body.default_category
    if body.machines is not None:
        s.options = {**s.options, "machines": sorted(set(body.machines))}
    if body.polygon_budget is not None:
        s.options = {**s.options, "polygon_budget": body.polygon_budget}
    audit(db, user.username, "shipment.update", "shipment", s.id, engine=s.engine, default_category=s.default_category)
    db.commit()
    return shipment_out(db, s)


@router.patch("/{shipment_id}/items/{item_id}")
def patch_item(shipment_id: str, item_id: str, body: ItemPatch, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    item = db.get(ShipmentItem, item_id)
    if item is None or item.shipment_id != s.id:
        raise HTTPException(404, "item not found")
    if item.status in ("queued",):
        raise HTTPException(409, "the item is already in the queue")
    if body.name is not None:
        item.name = body.name
    if body.category is not None:
        item.category = body.category
    if body.engine is not None:
        item.engine = "" if body.engine == "auto" else body.engine
    if body.machines is not None:
        item.machines = sorted(set(body.machines))
    if body.subject is not None or body.description is not None:
        edited = dict(item.analysis or {})
        if body.subject is not None:
            edited["subject"] = body.subject.strip()
            edited["subject_pt"] = ""
            if edited["subject"]:
                from assetforge_vision.identify import kind_from_words, tier_of

                edited["kind"] = kind_from_words(edited["subject"])  # the person's words replace the model's guess
                edited["tier"] = tier_of(edited["kind"], edited["subject"])
                item.category = edited["tier"]
        if body.description is not None:
            edited["description"] = body.description.strip()
        edited.update(valid=True, edited=True)
        item.analysis = edited
    if body.excluded is not None and item.status in ("ready", "excluded", "duplicate"):
        item.status = "excluded" if body.excluded else "ready"
    audit(db, user.username, "shipment.item.update", "shipment", s.id, item=item.id)
    db.commit()
    return item_out(item, s)


@router.post("/{shipment_id}/items/assign")
def bulk_assign(shipment_id: str, body: BulkAssign, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    q = select(ShipmentItem).where(ShipmentItem.shipment_id == s.id)
    if body.where_status:
        q = q.where(ShipmentItem.status == body.where_status)
    if body.where_category:
        q = q.where(ShipmentItem.category == ("" if body.where_category == "none" else body.where_category))
    changed = 0
    for item in db.scalars(q):
        if item.status == "queued":
            continue
        if body.set_engine is not None:
            item.engine = "" if body.set_engine == "auto" else body.set_engine
        if body.set_category is not None:
            item.category = body.set_category
        if body.set_machines is not None:
            item.machines = sorted(set(body.set_machines))
        changed += 1
    audit(db, user.username, "shipment.item.bulk", "shipment", s.id, changed=changed)
    db.commit()
    return {"changed": changed}


@router.post("/{shipment_id}/enqueue", status_code=201)
def enqueue(shipment_id: str, body: EnqueueIn, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    if s.status in ("extracting", "failed", "cancelled"):
        raise HTTPException(409, f"the shipment is {s.status}")
    return enqueue_items(request.app, db, s, user.username, body.priority)


@router.post("/{shipment_id}/reanalyze", status_code=202)
def reanalyze(shipment_id: str, body: ReanalyzeIn, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    """Read the images again, optionally with another vision AI. Items edited by hand keep what the person wrote."""
    s = get_shipment(db, shipment_id)
    if s.status not in ("ready", "queued"):
        raise HTTPException(409, "wait for the import to finish")
    if not vision_services(request.app.state.settings):
        raise HTTPException(409, "nenhuma IA de visão habilitada")
    s.options = {**s.options, "vision": body.vision}
    for item in db.scalars(select(ShipmentItem).where(ShipmentItem.shipment_id == s.id, ShipmentItem.status == "ready")):
        if (item.analysis or {}).get("edited"):
            continue
        if body.only_unreadable and (item.analysis or {}).get("valid"):
            continue
        item.analysis = {}
    s.status = "analyzing"
    audit(db, user.username, "shipment.reanalyze", "shipment", s.id, vision=body.vision)
    db.commit()
    request.app.state.import_pool.submit(run_pipeline, request.app, s.id)
    return shipment_out(db, s)


@router.post("/{shipment_id}/resume", status_code=202)
def resume(shipment_id: str, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    if s.status != "failed" or (s.progress or {}).get("refused"):
        raise HTTPException(409, "only a shipment that stopped on a transient error can be resumed; a refused archive must be uploaded again")
    s.status, s.error = "extracting", ""
    db.commit()
    request.app.state.import_pool.submit(run_pipeline, request.app, s.id)
    return shipment_out(db, s)


@router.post("/{shipment_id}/cancel")
def cancel(shipment_id: str, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    cancelled = 0
    if s.batch_id:
        from ..models import Job

        for job in db.scalars(select(Job).where(Job.batch_id == s.batch_id, Job.status.in_(("queued", "running")))):
            cancel_job(db, job)
            cancelled += 1
    s.status = "cancelled"
    audit(db, user.username, "shipment.cancel", "shipment", s.id, jobs=cancelled)
    db.commit()
    return shipment_out(db, s) | {"jobs_cancelled": cancelled}


def resume_interrupted(app) -> int:
    """Called at startup: shipments left in ``extracting``/``analyzing`` by a restart continue where they stopped (finished groups are skipped)."""
    n = 0
    with app.state.db.session() as db:
        for s in db.scalars(select(Shipment).where(Shipment.status.in_(("extracting", "analyzing")))):
            app.state.import_pool.submit(run_pipeline, app, s.id)
            n += 1
    return n


_ = (data_path, utcnow, VIEWS)
