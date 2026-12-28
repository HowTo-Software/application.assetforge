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
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from assetforge_contract import JobCreate
from assetforge_contract.engines import CATEGORIES, ENGINES, RECONSTRUCT
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, Field, ValidationError
from sqlalchemy import String, func, select
from sqlalchemy.orm import Session

from .. import folder_import
from ..ai import gateway
from ..archives import VIEWS, ArchiveError, Limits, group_images, group_items, iter_images, scan_archive
from ..db import chunked, utcnow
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


# ----------------------------------------------------------------------------- vision AI (LiteLLM gateway)
def vision_services(settings) -> list[str]:
    """The vision AIs: only the LiteLLM gateway (when configured)."""
    return gateway.vision_backends(settings)


def vision_model(value: Any) -> str | None:
    """The LiteLLM model a shipment reads its images with; older shipments stored a service index (0), which means the default alias."""
    return value if isinstance(value, str) and value else None


def check_vision_model(settings, model: str | None) -> None:
    """422 when the chosen model is not one the AssetForge key lists (when the gateway cannot be asked, the reading itself will say why)."""
    if not model:
        return
    try:
        names = {m["model"] for m in gateway.models(settings)}
    except gateway.GatewayError:
        return
    if model not in names:
        raise HTTPException(422, f"the LiteLLM key of AssetForge does not offer the model {model!r}")


def _ask_service(settings, png: bytes, task: str, timeout_s: int, model: str | None = None) -> dict[str, Any]:
    """One request to the gateway; returns the raw result {"answer": ...}. Raises RuntimeError with a readable reason."""
    try:
        return gateway.ask_vision(settings, png, task, timeout_s, model=model)
    except gateway.GatewayError as exc:
        raise RuntimeError(str(exc)) from exc


def read_with_vision(settings, png: bytes, size: tuple[int, int] | None, timeout_s: int = 900, model: str | None = None) -> dict[str, Any]:
    """Identify the object with a LiteLLM model: open vocabulary first (``task=identify``); when the answer does not fit it, the closed-list
    reading (``task=analysis``) is the fallback. ``model``: one the key lists (None = the ``assetforge-vision`` alias)."""
    from assetforge_vision.identify import parse_identification
    from assetforge_vision.schema import DescriptionError

    if not vision_services(settings):
        raise RuntimeError("nenhuma IA de visão habilitada (ASSETFORGE_LLM_GATEWAY_URL / ASSETFORGE_LLM_GATEWAY_KEY vazios)")
    raw = _ask_service(settings, png, "identify", timeout_s, model)
    try:
        ident = parse_identification(raw["answer"])
        return {"valid": True, "open": True, **ident.to_dict(), "model": raw.get("model")}
    except DescriptionError:
        pass  # the model ignored the open format: ask the closed-list reading instead
    from .vision import _describe_result

    raw = _ask_service(settings, png, "analysis", timeout_s, model)
    res = _describe_result(raw["answer"], size)
    res["model"] = raw.get("model")
    if res.get("valid"):
        from assetforge_vision.identify import tier_of

        res.update(open=False, kind=res.get("category"), tier=CATEGORY_FROM_VLM.get(res.get("category", "")) or tier_of("", res.get("subject") or ""))
    return res


def analyze_png(settings, png: bytes, size: tuple[int, int] | None, attempts: int = 2, model: str | None = None) -> dict[str, Any]:
    """One extra attempt when the model answers something that fails the strict schema (measured: valid JSON is not guaranteed)."""
    result: dict[str, Any] = {}
    for _ in range(attempts):
        result = read_with_vision(settings, png, size, model=model)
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


def run_pipeline(app, shipment_id: str, enqueue: bool = True) -> None:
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
            if enqueue and shipment.status == "ready" and shipment.options.get("auto_enqueue"):
                enqueue_items(app, db, shipment, shipment.created_by, int(shipment.options.get("priority", 0)))
    except Exception as exc:  # noqa: BLE001 - a crash must leave a readable failed state, never a silent hang
        log.exception("shipment %s failed", shipment_id)
        with app.state.db.session() as db:
            shipment = db.get(Shipment, shipment_id)
            if shipment is not None and shipment.status in ("extracting", "analyzing"):
                shipment.status, shipment.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
                db.commit()


def source_path(settings, shipment: Shipment) -> Path | None:
    """The read-only source folder of a folder import (None for an uploaded archive). Raises SourceError."""
    src = shipment.options.get("source")
    return folder_import.resolve(settings, src["source"], src.get("path", "")) if src else None


def _extract(app, db: Session, shipment: Shipment) -> None:
    settings = app.state.settings
    storage = app.state.storage
    try:
        folder = source_path(settings, shipment)
    except folder_import.SourceError as exc:
        shipment.status, shipment.error = "failed", str(exc)
        db.commit()
        return
    path = folder or data_path_for(storage.root, shipment.upload_id)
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
    groups = (group_items(scan.images) if folder is not None else group_images(scan.images)) if shipment.options.get("images", True) else []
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
    if folder is not None and shipment.options.get("meshes", True) and shipment.status != "cancelled":
        progress["phase"] = "meshes"
        if (earlier := (shipment.progress or {}).get("import_batch")):
            progress["import_batch"] = earlier  # a resumed import keeps queuing into (and cancelling) the same batch
        _set_progress(db, shipment, **progress)

        def cancelled() -> bool:
            db.refresh(shipment)
            return shipment.status == "cancelled"

        folder_import.import_meshes(db, storage, settings, shipment.options["source"]["source"], shipment.options["source"].get("path", ""),
                                    folder, progress, on_progress=lambda p: _set_progress(db, shipment, **p),
                                    created_by=shipment.created_by, priority=int(shipment.options.get("priority", 0)), cancelled=cancelled)
        progress["phase"] = "extracted"
        if cancelled():
            if progress.get("import_batch"):  # jobs queued between the cancel and the loop noticing it
                from ..models import Job

                for job in db.scalars(select(Job).where(Job.batch_id == progress["import_batch"], Job.status.in_(("queued", "running")))):
                    cancel_job(db, job)
            _set_progress(db, shipment, **progress)
            return
    if folder is None and not shipment.options.get("keep_archive") and not pending and shipment.status != "cancelled":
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
    only = set(shipment.options.get("analyze_ids") or [])  # a bulk "read with the AI" reads just the chosen items
    todo = [i for i in items if not i.analysis and (not only or i.id in only)]
    done, failed, note = len(items) - len(todo), 0, ""
    for n, item in enumerate(todo, 1):
        front = refs_dir / f"{item.views.get('front', '')}.png"
        if not front.is_file():
            continue
        try:
            from PIL import Image

            with Image.open(front) as im:
                size = im.size
            res = analyze_png(settings, front.read_bytes(), size, model=vision_model(shipment.options.get("vision")))
        except RuntimeError as exc:  # the gateway is down or refused: keep the items usable and say so
            note = f"leitura pela IA interrompida: {exc}"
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
    if only:
        shipment.options = {k: v for k, v in shipment.options.items() if k != "analyze_ids"}
    shipment.status = "ready"
    _set_progress(db, shipment, analysis=note or f"{done}/{len(items)} lidos pela IA", analysis_invalid=failed)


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
    vision: str | None = Field(default=None, pattern=gateway.MODEL_NAME)  # LiteLLM model that reads the images (GET /shipments/vision); None = assetforge-vision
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


class FolderImport(BaseModel):
    """Import a folder of a read-only source (GET /shipments/sources): each sub-folder is one item."""

    source: str = Field(min_length=1, max_length=64)
    path: str = Field(default="", max_length=1024)
    name: str | None = Field(default=None, max_length=160)
    images: bool = True  # images -> Hank Assets items (read by the vision model, then queued for 3D)
    meshes: bool = True  # .glb/.gltf/.obj/.fbx -> Library assets (converted to GLB)
    engine: Literal["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python"] = "auto"
    analyze: bool = True
    vision: str | None = Field(default=None, pattern=gateway.MODEL_NAME)
    auto_enqueue: bool = False
    machines: Machines = Field(default_factory=list, max_length=2)
    resolution: Literal[512, 1024, 1536] = 1024
    polygon_budget: PolygonBudget = 10_000
    priority: int = Field(default=0, ge=-100, le=100)


class ReanalyzeIn(BaseModel):
    vision: str | None = Field(default=None, pattern=gateway.MODEL_NAME)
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
    """The LiteLLM models that can read the images: the ones the AssetForge key lists, the default alias first.
    ``vision`` is what the gateway says about image input (None = it does not say)."""
    settings = request.app.state.settings
    default = settings.llm_gateway_vision_model
    if not vision_services(settings):
        return {"enabled": False, "ready": False, "default": default, "items": [], "reason": "gateway LiteLLM não configurado"}
    try:
        items = gateway.models(settings)
    except gateway.GatewayError as exc:
        return {"enabled": True, "ready": False, "default": default, "items": [], "reason": str(exc)}
    items.sort(key=lambda m: m["model"] != default)
    for m in items:
        m["default"] = m["model"] == default
    ready = any(m["default"] for m in items)
    return {"enabled": True, "ready": ready, "default": default, "items": items,
            "reason": None if ready else f"a chave não oferece o apelido {default}; escolha um modelo da lista"}


@router.get("/sources", dependencies=[Depends(require_viewer)])
def import_sources(request: Request) -> list[dict[str, Any]]:
    """Read-only folders this server can import from (ASSETFORGE_IMPORT_SOURCES)."""
    return [{"name": n, "available": p.is_dir()} for n, p in folder_import.sources(request.app.state.settings).items()]


@router.get("/sources/{source}", dependencies=[Depends(require_viewer)])
def browse_source(source: str, request: Request, path: str = Query("", max_length=1024)) -> dict[str, Any]:
    """Sub-folders of a source folder with how many images and meshes each one holds."""
    try:
        return folder_import.browse(request.app.state.settings, source, path)
    except folder_import.SourceError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/from-folder", status_code=202)
def import_folder(body: FolderImport, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    """A shipment from a source folder: images -> items, meshes -> Library. The source is only read."""
    settings = request.app.state.settings
    if not (body.images or body.meshes):
        raise HTTPException(422, "choose images, meshes or both")
    try:
        folder = folder_import.resolve(settings, body.source, body.path)
    except folder_import.SourceError as exc:
        raise HTTPException(404, str(exc)) from exc
    root = folder_import.sources(settings)[body.source].resolve()
    rel = "" if folder == root else folder.relative_to(root).as_posix()
    for other in db.scalars(select(Shipment).where(Shipment.status.in_(("extracting", "analyzing")), Shipment.upload_id == "")):
        if other.options.get("source") == {"source": body.source, "path": rel}:
            raise HTTPException(409, f"this folder is already being imported ({other.id})")
    check_vision_model(settings, body.vision)
    s = Shipment(id=new_id("shp_"), name=body.name or folder.name or body.source, upload_id="", engine=body.engine, default_category="",
                 created_by=user.username,
                 options={"source": {"source": body.source, "path": rel}, "images": body.images, "meshes": body.meshes, "analyze": body.analyze,
                          "auto_enqueue": body.auto_enqueue, "machines": sorted(set(body.machines)), "resolution": body.resolution,
                          "priority": body.priority, "polygon_budget": body.polygon_budget, "vision": body.vision},
                 progress={"phase": "queued"})
    db.add(s)
    audit(db, user.username, "shipment.import_folder", "shipment", s.id, source=body.source, path=rel)
    db.commit()
    request.app.state.import_pool.submit(run_pipeline, request.app, s.id)
    return shipment_out(db, s)


@router.post("", status_code=202)
def create_shipment(body: ShipmentCreate, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    upload = db.get(UploadSession, body.upload_id)
    if upload is None:
        raise HTTPException(404, "upload not found")
    if upload.status != "complete":
        raise HTTPException(409, "finish the upload first (POST /uploads/{id}/complete)")
    if db.scalar(select(Shipment.id).where(Shipment.upload_id == upload.id, Shipment.status.in_(("extracting", "analyzing")))):
        raise HTTPException(409, "this archive is already being processed")
    check_vision_model(request.app.state.settings, body.vision)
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
                        q: str | None = Query(None, max_length=120), limit: int = Query(100, ge=1, le=100_000), offset: int = Query(0, ge=0)) -> dict:
    """The shipment with one page of its items (filtered by status/category/text); ``items_total`` counts every match."""
    s = get_shipment(db, shipment_id)
    stmt = _items_query(s, status, category, q)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    items = list(db.scalars(stmt.order_by(ShipmentItem.name).limit(limit).offset(offset)))
    return shipment_out(db, s) | {"items": [item_out(i, s) for i in items], "items_total": total}


def _items_query(s: Shipment, status: str | None = None, category: str | None = None, text: str | None = None):
    stmt = select(ShipmentItem).where(ShipmentItem.shipment_id == s.id)
    if status:
        stmt = stmt.where(ShipmentItem.status == status)
    if category:
        stmt = stmt.where(ShipmentItem.category == ("" if category == "none" else category))
    if text and text.strip():
        like = f"%{text.strip()}%"  # the name, or what the AI called it (inside the JSON analysis)
        stmt = stmt.where(ShipmentItem.name.ilike(like) | func.cast(ShipmentItem.analysis, String).ilike(like))
    return stmt


class ItemsBulk(BaseModel):
    """One action on several items: the chosen ``ids``, or ``all`` items matching ``status``/``q`` (what the page shows)."""

    action: Literal["reanalyze", "exclude", "include", "delete"]
    ids: list[str] = Field(default_factory=list, max_length=100_000)
    all: bool = False
    status: str | None = None
    q: str | None = Field(default=None, max_length=120)
    vision: str | None = Field(default=None, pattern=gateway.MODEL_NAME)


@router.post("/{shipment_id}/items/bulk")
def items_bulk(shipment_id: str, body: ItemsBulk, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    """Read with the AI again (fills "what it is"), exclude, include or delete many items at once."""
    s = get_shipment(db, shipment_id)
    if not body.ids and not body.all:
        raise HTTPException(422, "choose items (ids) or all")
    if s.status in ("extracting", "analyzing"):
        raise HTTPException(409, "wait until the shipment finishes importing/reading, or cancel it")
    stmt = _items_query(s, body.status, None, body.q)
    pages = [stmt.where(ShipmentItem.id.in_(ids)) for ids in chunked(body.ids)] if body.ids else [stmt]
    items = [i for page in pages for i in db.scalars(page)]
    settings = request.app.state.settings
    changed = 0
    if body.action == "reanalyze":
        if not vision_services(settings):
            raise HTTPException(409, "nenhuma IA de visão habilitada (configure o gateway LiteLLM)")
        check_vision_model(settings, body.vision)
        chosen = []
        for i in items:
            if i.status == "ready" and not (body.all and (i.analysis or {}).get("edited")):  # picked by hand: read even if edited
                i.analysis = {}
                chosen.append(i.id)
        changed = len(chosen)
        if changed:
            s.options = {**s.options, "analyze_ids": chosen, **({"vision": body.vision} if body.vision is not None else {})}
            s.status = "analyzing"
    elif body.action in ("exclude", "include"):
        frm, to = (("ready", "duplicate"), "excluded") if body.action == "exclude" else (("excluded",), "ready")
        for i in items:
            if i.status in frm:
                i.status, changed = to, changed + 1
    else:  # delete: the pictures go with them, unless a 3D job still uses them
        storage = request.app.state.storage
        for i in items:
            if i.status == "queued":
                continue
            if not i.job_id:
                for r in (i.views or {}).values():
                    if r.startswith("ref_"):
                        (storage.root / "references" / f"{r}.png").unlink(missing_ok=True)
            db.delete(i)
            changed += 1
    audit(db, user.username, f"shipment.items.{body.action}", "shipment", s.id, items=changed, all=body.all)
    db.commit()
    if body.action == "reanalyze" and changed:
        request.app.state.import_pool.submit(run_pipeline, request.app, s.id, False)
    return {"action": body.action, "changed": changed, "skipped": len(items) - changed}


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
    check_vision_model(request.app.state.settings, body.vision)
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
    batches = [b for b in (s.batch_id, (s.progress or {}).get("import_batch")) if b]  # its 3D jobs and its mesh-import jobs
    if batches:
        from ..models import Job

        for job in db.scalars(select(Job).where(Job.batch_id.in_(batches), Job.status.in_(("queued", "running")))):
            cancel_job(db, job)
            cancelled += 1
    s.status = "cancelled"
    audit(db, user.username, "shipment.cancel", "shipment", s.id, jobs=cancelled)
    db.commit()
    return shipment_out(db, s) | {"jobs_cancelled": cancelled}


@router.delete("/{shipment_id}")
def delete_shipment(shipment_id: str, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    """Delete a shipment: its items, the pictures nothing else uses and its uploaded archive. 3D jobs already finished and the
    Library assets (generated or imported) stay. Refused while it is importing/reading or while its 3D jobs are still active."""
    from ..models import Job

    s = get_shipment(db, shipment_id)
    if s.status in ("extracting", "analyzing"):
        raise HTTPException(409, "cancel the shipment first")
    if s.batch_id and db.scalar(select(func.count()).select_from(Job).where(Job.batch_id == s.batch_id, Job.status.in_(("queued", "running")))):
        raise HTTPException(409, "its 3D jobs are still queued or running: cancel the shipment first")
    storage = request.app.state.storage
    items = list(db.scalars(select(ShipmentItem).where(ShipmentItem.shipment_id == s.id)))
    refs = {r for i in items if not i.job_id for r in (i.views or {}).values()}  # pictures a 3D job may still need are kept
    for i in items:
        db.delete(i)
    for r in refs:
        if r.startswith("ref_"):
            (storage.root / "references" / f"{r}.png").unlink(missing_ok=True)
    if s.upload_id:
        import shutil

        shutil.rmtree(storage.root / "uploads" / s.upload_id, ignore_errors=True)
        upload = db.get(UploadSession, s.upload_id)
        if upload is not None:
            upload.status = "deleted"
    db.delete(s)
    audit(db, user.username, "shipment.delete", "shipment", shipment_id, items=len(items))
    db.commit()
    return {"deleted": shipment_id, "items": len(items)}


def resume_interrupted(app) -> int:
    """Called at startup: shipments left in ``extracting``/``analyzing`` by a restart continue where they stopped (finished groups are skipped)."""
    n = 0
    with app.state.db.session() as db:
        for s in db.scalars(select(Shipment).where(Shipment.status.in_(("extracting", "analyzing")))):
            app.state.import_pool.submit(run_pipeline, app, s.id)
            n += 1
    return n


_ = (data_path, utcnow, VIEWS)
