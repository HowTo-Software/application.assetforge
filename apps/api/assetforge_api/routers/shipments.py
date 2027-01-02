"""Shipments ("remessas"): an uploaded archive or a source folder of reference images -> asset items -> a queue of 3D reconstruction jobs.

    upload (chunked, see uploads.py) -> POST /shipments -> background import (../shipment_import.py) -> review / choose engines ->
    POST /shipments/{id}/enqueue (or ``auto_enqueue``)

Engine choice: per shipment (``auto`` or a specific engine), per category through bulk assignment, or per item.
"""

from __future__ import annotations

import shutil
from typing import Annotated, Any, Literal

from assetforge_contract.engines import CATEGORIES, ENGINES
from assetforge_vision.identify import kind_from_words, tier_of
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import String, func, select
from sqlalchemy.orm import Session

from .. import folder_import, shipment_import
from ..ai import gateway, vision
from ..db import chunked
from ..models import Batch, Job, Shipment, ShipmentItem, UploadSession, User, Worker, new_id
from ..scheduler import cancel_job, machine_of
from ..scheduler.core import MACHINES
from ..security import get_db, require_operator, require_viewer
from ..services import audit
from .jobs import batch_out

router = APIRouter(prefix="/shipments", tags=["shipments"])
Machines = list[Literal["4090", "spark"]]  # which GPU machine(s) may render; empty = automatic (the scheduler picks the best free one)


# ----------------------------------------------------------------------------- API
def _check_budget(value: int) -> int:
    if value and value < 200:
        raise ValueError("polygon_budget must be 0 (keep the engine mesh) or at least 200 triangles")
    return value


PolygonBudget = Annotated[int, Field(ge=0, le=2_000_000), AfterValidator(_check_budget)]


class ShipmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    upload_id: str = Field(pattern=r"^upl_[0-9a-f]{12}$")
    engine: Literal["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python", "blender-agent"] = "auto"
    default_category: Literal["building", "vehicle", "npc", "prop"] | None = None
    analyze: bool = True
    vision: str | None = Field(default=None, pattern=gateway.MODEL_NAME)  # gateway model that reads the images (GET /shipments/vision); None = assetforge-vision
    auto_enqueue: bool = False
    machines: Machines = Field(default_factory=list, max_length=2)
    keep_archive: bool = False  # by default the uploaded archive is deleted once every image has been imported (saves up to 5 GB per shipment)
    resolution: Literal[512, 1024, 1536] = 1024
    polygon_budget: PolygonBudget = 10_000  # triangles of each delivered model; 0 = keep the engine's dense mesh
    priority: int = Field(default=0, ge=-100, le=100)


class ShipmentPatch(BaseModel):
    polygon_budget: PolygonBudget | None = None
    machines: Machines | None = Field(default=None, max_length=2)
    engine: Literal["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python", "blender-agent"] | None = None
    default_category: Literal["building", "vehicle", "npc", "prop"] | None = None


class ItemPatch(BaseModel):
    machines: Machines | None = Field(default=None, max_length=2)  # [] = follow the shipment
    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: Literal["building", "vehicle", "npc", "prop"] | None = None
    engine: Literal["", "auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python", "blender-agent"] | None = None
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
    engine: Literal["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python", "blender-agent"] = "auto"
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
    set_engine: Literal["", "auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python", "blender-agent"] | None = None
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
        batch = db.get(Batch, s.batch_id)
        if batch:
            out["batch"] = batch_out(db, batch)
    return out


def item_out(i: ShipmentItem, s: Shipment) -> dict[str, Any]:
    return {"id": i.id, "name": i.name, "status": i.status, "category": i.category or None, "engine": i.engine or None, "machines": i.machines or [],
            "effective_engine": shipment_import.effective_engine(s, i) if i.status == "ready" else None, "views": sorted(i.views), "sources": i.sources, "analysis": i.analysis or None,
            "error": i.error or None, "job_id": i.job_id, "front_reference": i.views.get("front")}


def get_shipment(db: Session, shipment_id: str) -> Shipment:
    s = db.get(Shipment, shipment_id)
    if s is None:
        raise HTTPException(404, "shipment not found")
    return s


@router.get("/engines", dependencies=[Depends(require_viewer)])
def engines(db: Session = Depends(get_db)) -> dict[str, Any]:
    workers = list(db.scalars(select(Worker).where(Worker.state == "enabled")))
    options = [{"id": "auto", "label": "Automático (melhor por categoria)", "views": ["front"], "by_category": shipment_import.ENGINE_BY_CATEGORY,
                "note": "tabela provisória baseada em 3 pareceres do Gemini; o agendador escolhe o worker livre"}]
    for key, entry in ENGINES.items():
        options.append({"id": key, **entry, "workers": sum(1 for w in workers if f"engine.{key}" in (w.capabilities or {}).get("features", [])),
                        "experimental": True, "commercial_status": "pending"})
    options.append({"id": shipment_import.OBJECT_AGENT, "label": "AI agent (Blender)", "views": ["front"],
                    "workers": sum(1 for w in workers if "agent.object-cut" in (w.capabilities or {}).get("features", []))})
    online = [w for w in workers if w.kind == "nvidia"]
    machines = {m: sum(1 for w in online if machine_of(w) == m) for m in MACHINES}
    return {"items": options, "categories": list(CATEGORIES), "machines": machines}


@router.get("/vision", dependencies=[Depends(require_viewer)])
def vision_models(request: Request) -> dict[str, Any]:
    """The gateway models that can read the images: the ones the AssetForge key lists, the default alias first.
    ``vision`` is what the gateway says about image input (None = it does not say)."""
    settings = request.app.state.settings
    default = settings.llm_gateway_vision_model
    if not gateway.configured(settings):
        return {"enabled": False, "ready": False, "default": default, "items": [], "reason": f"{gateway.NAME} não configurado"}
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
    return [{"name": n, "available": folder_import.available(p)} for n, p in folder_import.sources(request.app.state.settings).items()]


@router.get("/sources/{source}", dependencies=[Depends(require_viewer)])
def browse_source(source: str, request: Request, path: str = Query("", max_length=1024)) -> dict[str, Any]:
    """Sub-folders of a source folder with how many images and meshes each one holds."""
    try:
        return folder_import.browse(request.app.state.settings, source, path)
    except folder_import.SourceError as exc:
        raise HTTPException(404, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, f"the folder cannot be read now: {exc.strerror or type(exc).__name__}") from exc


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
    vision.check_model(settings, body.vision)
    s = Shipment(id=new_id("shp_"), name=body.name or folder.name or body.source, upload_id="", engine=body.engine, default_category="",
                 created_by=user.username,
                 options={"source": {"source": body.source, "path": rel}, "images": body.images, "meshes": body.meshes, "analyze": body.analyze,
                          "auto_enqueue": body.auto_enqueue, "machines": sorted(set(body.machines)), "resolution": body.resolution,
                          "priority": body.priority, "polygon_budget": body.polygon_budget, "vision": body.vision},
                 progress={"phase": "queued"})
    db.add(s)
    audit(db, user.username, "shipment.import_folder", "shipment", s.id, source=body.source, path=rel)
    db.commit()
    shipment_import.start(request.app, s.id)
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
    vision.check_model(request.app.state.settings, body.vision)
    s = Shipment(id=new_id("shp_"), name=body.name, upload_id=upload.id, engine=body.engine, default_category=body.default_category or "", created_by=user.username,
                 options={"analyze": body.analyze, "auto_enqueue": body.auto_enqueue, "keep_archive": body.keep_archive,
                          "machines": sorted(set(body.machines)), "resolution": body.resolution, "priority": body.priority,
                          "polygon_budget": body.polygon_budget,
                          "vision": body.vision},
                 progress={"phase": "queued"})
    db.add(s)
    audit(db, user.username, "shipment.create", "shipment", s.id, upload=upload.id, filename=upload.filename)
    db.commit()
    shipment_import.start(request.app, s.id)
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
        if not gateway.configured(settings):
            raise HTTPException(409, f"nenhuma IA de visão habilitada (configure o {gateway.NAME})")
        vision.check_model(settings, body.vision)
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
        shipment_import.start(request.app, s.id, enqueue=False)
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
    return shipment_import.enqueue_items(request.app, db, s, user.username, body.priority)


@router.post("/{shipment_id}/reanalyze", status_code=202)
def reanalyze(shipment_id: str, body: ReanalyzeIn, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    """Read the images again, optionally with another vision AI. Items edited by hand keep what the person wrote."""
    s = get_shipment(db, shipment_id)
    if s.status not in ("ready", "queued"):
        raise HTTPException(409, "wait for the import to finish")
    if not gateway.configured(request.app.state.settings):
        raise HTTPException(409, "nenhuma IA de visão habilitada")
    vision.check_model(request.app.state.settings, body.vision)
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
    shipment_import.start(request.app, s.id)
    return shipment_out(db, s)


@router.post("/{shipment_id}/resume", status_code=202)
def resume(shipment_id: str, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    if s.status != "failed" or (s.progress or {}).get("refused"):
        raise HTTPException(409, "only a shipment that stopped on a transient error can be resumed; a refused archive must be uploaded again")
    s.status, s.error = "extracting", ""
    db.commit()
    shipment_import.start(request.app, s.id)
    return shipment_out(db, s)


@router.post("/{shipment_id}/cancel")
def cancel(shipment_id: str, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = get_shipment(db, shipment_id)
    cancelled = 0
    batches = [b for b in (s.batch_id, (s.progress or {}).get("import_batch")) if b]  # its 3D jobs and its mesh-import jobs
    if batches:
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
        shutil.rmtree(storage.root / "uploads" / s.upload_id, ignore_errors=True)
        upload = db.get(UploadSession, s.upload_id)
        if upload is not None:
            upload.status = "deleted"
    db.delete(s)
    audit(db, user.username, "shipment.delete", "shipment", shipment_id, items=len(items))
    db.commit()
    return {"deleted": shipment_id, "items": len(items)}
