"""Import of a shipment, in the background: an archive or folder of reference images becomes asset items, then a queue of 3D jobs.

    scan -> safe in-memory extraction -> image validation -> grouping into assets -> duplicate detection -> reading by the vision model
    (what each thing is) -> items ``ready`` -> one batch of ``experimental.reconstruct`` jobs, when the shipment asks for it

Everything here is resumable: a restart continues where it stopped. Placement on machines and their CPU/RAM/VRAM limits stay the scheduler's
job: this module only creates jobs, it never runs a model.
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

from assetforge_contract import JobCreate
from assetforge_contract.engines import CATEGORIES, ENGINES, RECONSTRUCT
from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import folder_import
from .ai import gateway, vision
from .archives import ArchiveError, Limits, group_images, group_items, iter_images, scan_archive
from .models import Batch, Job, Shipment, ShipmentItem, UploadSession, User
from .routers.jobs import create_job
from .routers.references import decode_reference
from .scheduler import cancel_job
from .services import audit, emit_event

log = logging.getLogger("assetforge.shipments")

# Provisional: Gemini opinions on the 3 test models in docs/HANDOFF.md (residential 7.5 TRELLIS.2 vs 3.5 SV; truck 8.5 SV vs 6.5 TRELLIS.2; worker 9.2 SV vs 8.5).
ENGINE_BY_CATEGORY = {"building": "trellis2-gguf", "vehicle": "pixal3d-sv", "npc": "pixal3d-sv", "prop": "trellis2-gguf"}
OBJECT_AGENT = "blender-agent"  # not a reconstruction engine: an AI writes a Blender script (``agent.object``), on a CPU worker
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
    common = {"name": item.name, "formats": ["glb"], "priority": priority, "idempotency_key": f"shipment-item:{item.id}",
              "tags": ["remessa", shipment.id, *([str(item.analysis["subject"])[:40]] if (item.analysis or {}).get("subject") else [])]}
    budget = int(shipment.options.get("polygon_budget", 10_000))
    if engine == OBJECT_AGENT:
        views = [item.views[v] for v in ("front", "right", "back", "three_quarter") if v in item.views]
        if "front" not in item.views:
            raise ValueError("o agente de IA precisa da vista front")
        return common | {"job_type": "agent.object",
                         "params": {"reference_ids": views, "category": category, "subject": str((item.analysis or {}).get("subject") or "")[:200],
                                    "polygon_budget": budget or 2_000_000}}  # 0 = no reduction
    entry = ENGINES[engine]
    missing = [v for v in entry["views"] if v not in item.views]
    if missing:
        raise ValueError(f"o motor {engine} precisa das vistas {', '.join(entry['views'])}; faltam: {', '.join(missing)}")
    resolution = int(shipment.options.get("resolution", 1024))
    if resolution not in entry["resolutions"]:
        resolution = 1024 if 1024 in entry["resolutions"] else entry["resolutions"][0]
    machines = item.machines or shipment.options.get("machines") or []
    return common | {"job_type": RECONSTRUCT, "machines": machines,
            "params": {"engine": engine, "category": category, "resolution": resolution,
                       "references": {v: item.views[v] for v in entry["views"]},
                       "polygon_budget": budget}}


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


# ----------------------------------------------------------------------------- background pipeline
def chosen_model(value: Any) -> str | None:
    """The model a shipment reads its images with; older shipments stored a service index (0), which means the default alias."""
    return value if isinstance(value, str) and value else None


def start(app, shipment_id: str, enqueue: bool = True) -> None:
    """Run the pipeline in the import pool. Its log lines keep the id of the request that started it."""
    app.state.import_pool.submit(contextvars.copy_context().run, run_pipeline, app, shipment_id, enqueue)


def _low_priority(settings) -> None:
    if settings.import_nice and hasattr(os, "setpriority") and hasattr(os, "PRIO_PROCESS"):
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), settings.import_nice)
        except OSError:  # only a courtesy to the other services
            log.debug("the import keeps its normal priority", exc_info=True)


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
            log.info("shipment import running", extra={"shipment": shipment.id, "phase": shipment.status})
            if shipment.status == "extracting":
                _extract(app, db, shipment)
            db.refresh(shipment)
            if shipment.status == "analyzing":
                _analyze(app, db, shipment)
            db.refresh(shipment)
            if enqueue and shipment.status == "ready" and shipment.options.get("auto_enqueue"):
                enqueue_items(app, db, shipment, shipment.created_by, int(shipment.options.get("priority", 0)))
    except Exception as exc:  # noqa: BLE001 - a crash must leave a readable failed state, never a silent hang
        log.exception("shipment failed", extra={"shipment": shipment_id})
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
                            engine=engine if engine in (*ENGINES, OBJECT_AGENT) else "", views=st["views"], sources=g.members, sha256=sha, error=error))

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
                for job in db.scalars(select(Job).where(Job.batch_id == progress["import_batch"], Job.status.in_(("queued", "running")))):
                    cancel_job(db, job)
            _set_progress(db, shipment, **progress)
            return
    if folder is None and not shipment.options.get("keep_archive") and not pending and shipment.status != "cancelled":
        shutil.rmtree(storage.root / "uploads" / shipment.upload_id, ignore_errors=True)
        upload = db.get(UploadSession, shipment.upload_id)
        if upload is not None:
            upload.status = "deleted"
        progress["archive_deleted"] = True
    analyze = bool(shipment.options.get("analyze", True)) and gateway.configured(settings)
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
            with Image.open(front) as im:
                size = im.size
            res = vision.identify_with_retry(settings, front.read_bytes(), size, model=chosen_model(shipment.options.get("vision")))
        except gateway.GatewayError as exc:  # the gateway is down or refused: keep the items usable and say so
            note = f"leitura pela IA interrompida: {exc}"
            log.warning("image reading stopped", extra={"shipment": shipment.id, "item": item.id, "read": done, "of": len(items), "err": str(exc)})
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


def resume_interrupted(app) -> int:
    """Called at startup: shipments left in ``extracting``/``analyzing`` by a restart continue where they stopped (finished groups are skipped)."""
    n = 0
    with app.state.db.session() as db:
        for s in db.scalars(select(Shipment).where(Shipment.status.in_(("extracting", "analyzing")))):
            start(app, s.id)
            n += 1
    return n
