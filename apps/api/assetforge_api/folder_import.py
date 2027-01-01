"""Import from read-only source folders (for example a NAS share mounted into the API container).

Every picture under the chosen folder (texture maps excluded) becomes its own Hank Assets item (read by the gateway's vision model,
then queued for 3D) and every finished mesh (.glb, .gltf, .obj, .fbx) goes straight into the Library as an asset, named after its
top-level folder. Nothing is ever written
to the source: meshes are converted to GLB into the AssetForge storage. A re-import skips meshes whose file did not change and
adds a new version when it did.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from assetforge_export.mesh_import import (  # noqa: F401 - to_glb is re-exported for callers of this module
    GENERATOR_ID, JOB_TYPE, MESH_EXT, SIDECAR_EXT, build_version, sha256_of, to_glb, write_thumbnail)
from sqlalchemy import select
from sqlalchemy.orm import Session

from .archives import _PREFERRED, IMAGE_EXT, _is_junk, is_texture, walk_dir
from .models import Asset, AssetVersion, Batch, Job, Worker
from .services import emit_event

log = logging.getLogger("assetforge.folder_import")

NAS_ROOT = Path("/data/sources")  # where add-nas-source.sh and nas_source.sh mount each NAS folder, in the API container


class SourceError(ValueError):
    """A source or path that cannot be used (the message is safe to show)."""


def sources(settings) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for part in (settings.import_sources or "").split(","):
        name, sep, path = part.strip().partition("=")
        if sep and name.strip() and path.strip():
            out[name.strip()] = Path(path.strip())
    return out


def available(root: Path) -> bool:
    """Whether a source can be read now. A NAS folder must be mounted: files left under its mount point are not the NAS. Any other
    folder only has to hold something."""
    if root.parent == NAS_ROOT and not os.path.ismount(root):
        return False
    try:
        with os.scandir(root) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def resolve(settings, source: str, rel: str = "") -> Path:
    """The folder ``rel`` inside ``source``; refuses anything that would leave the source (``..``, absolute paths, links)."""
    roots = sources(settings)
    if source not in roots:
        raise SourceError(f"unknown import source {source!r}")
    root = roots[source].resolve()
    if not available(root):
        raise SourceError(f"import source {source!r} is empty or its NAS is not mounted")
    rel = (rel or "").replace("\\", "/").strip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise SourceError("path leaves the source")
    target = root.joinpath(*parts).resolve() if parts else root
    if target != root and root not in target.parents:
        raise SourceError("path leaves the source")
    if not target.is_dir():
        raise SourceError(f"folder not found: {rel or '/'}")
    return target


def _count(d: Path) -> tuple[int, int]:
    """Pictures (texture maps excluded) and meshes in a folder, at any depth."""
    images = meshes = 0
    for n, _ in walk_dir(d):
        ext = PurePosixPath(n).suffix.lower()
        images += ext in IMAGE_EXT and not is_texture(n)
        meshes += ext in MESH_EXT
    return images, meshes


def browse(settings, source: str, rel: str = "", limit: int = 3000, count_limit: int = 150) -> dict[str, Any]:
    """Sub-folders of a folder (first ``limit``). Each one's pictures and meshes at any depth are counted only when there are at most
    ``count_limit`` sub-folders (a NAS walk is slow); otherwise the counts are null."""
    folder = resolve(settings, source, rel)
    dirs = sorted((d for d in folder.iterdir() if d.is_dir() and not d.is_symlink() and not d.name.startswith(".")), key=lambda d: d.name.lower())
    counted = len(dirs) <= count_limit
    items = []
    for d in dirs[:limit]:
        try:
            images, meshes = _count(d) if counted else (None, None)
        except OSError:
            images = meshes = None
        items.append({"name": d.name, "images": images, "meshes": meshes})
    here = [f for f in folder.iterdir() if f.is_file()]
    return {"source": source, "path": (rel or "").strip("/"), "folders": items, "folders_total": len(dirs),
            "images": sum(f.suffix.lower() in IMAGE_EXT for f in here), "meshes": sum(f.suffix.lower() in MESH_EXT for f in here)}


def mesh_files(folder: Path) -> list[tuple[str, Path]]:
    return [(n, p) for n, p in walk_dir(folder) if PurePosixPath(n).suffix.lower() in MESH_EXT and not _is_junk(n)]


def asset_id_for(source: str, rel: str) -> str:
    """Stable id per source file, so a re-import updates the same Library asset."""
    return "imp_" + hashlib.sha1(f"{source}:{rel}".encode()).hexdigest()[:20]


def thumbnail_candidates(folder: Path) -> list[Path]:
    """The item's own pictures (any depth, never a texture map), best first: named like the folder, then a preferred word, then shallow."""
    key = folder.name.lower()
    pics = [(n, p) for n, p in walk_dir(folder) if PurePosixPath(n).suffix.lower() in IMAGE_EXT and not is_texture(n)]
    pics.sort(key=lambda np_: (0 if PurePosixPath(np_[0]).stem.lower() == key else 1 if any(w in PurePosixPath(np_[0]).stem.lower() for w in _PREFERRED) else 2,
                               np_[0].count("/"), np_[0]))
    return [p for _, p in pics[:5]]


def import_mesh(db: Session, storage, settings, source: str, rel: str, src: Path, name: str, category: str = "", item_dir: Path | None = None) -> str:
    """One mesh file -> a Library asset version, in this process. Returns "created", "updated" or "unchanged". Raises ValueError when the
    file cannot be used (too big, cannot be converted, broken GLB)."""
    if src.stat().st_size > settings.import_max_mesh_mb * 1024 * 1024:
        raise ValueError(f"larger than {settings.import_max_mesh_mb} MB")
    sha = sha256_of(src)
    asset_id = asset_id_for(source, rel)
    asset = db.get(Asset, asset_id)
    if _unchanged(db, asset, sha):
        return "unchanged"
    version = (asset.current_version if asset else 0) + 1
    work = storage.staging / f"import-{uuid.uuid4().hex[:12]}"
    try:
        manifest, validation, files = build_version(src, work, asset_id=asset_id, version=version, name=name, category=category,
                                                    source=source, rel=rel, sha=sha, thumbnails=thumbnail_candidates(item_dir or src.parent))
        dest = storage.asset_dir(asset_id, version)
        if dest.exists():
            shutil.rmtree(dest)  # leftover of an import that crashed before its database row: the row is what counts
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work), str(dest))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if asset is None:
        asset = Asset(id=asset_id, name=name, category=category, tags=["imported", source], generator_id=GENERATOR_ID)
        db.add(asset)
        db.flush()
        emit_event(db, "asset.created", asset.id, name=name)
        result = "created"
    else:
        emit_event(db, "asset.version_created", asset.id, version=version)
        asset.review_status = "pending"
        result = "updated"
    asset.current_version = version
    db.add(AssetVersion(asset_id=asset_id, version=version, files=files, manifest=manifest, validation=validation,
                        triangle_count=manifest["triangle_count"], engine="import", note=f"imported from {source}:{rel}"))
    db.commit()
    return result


def _unchanged(db: Session, asset: Asset | None, sha: str) -> bool:
    if asset is None:
        return False
    current = db.scalar(select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == asset.current_version))
    return current is not None and (current.manifest.get("source") or {}).get("sha256") == sha


# ----------------------------------------------------------------------------- offloading to CPU workers
def offload_features(db: Session, settings) -> set[str]:
    """The import capabilities of the CPU workers that can take jobs now (empty = convert in this process)."""
    if getattr(settings, "import_offload", "auto") == "off":
        return set()
    from .scheduler.core import worker_online

    feats: set[str] = set()
    for w in db.scalars(select(Worker).where(Worker.state == "enabled", Worker.kind != "nvidia")):
        if worker_online(w, settings):
            feats |= {f for f in (w.capabilities or {}).get("features", []) if f.startswith(JOB_TYPE)}
    return feats


def requirements_for_import(fmt: str) -> dict[str, Any]:
    features = [JOB_TYPE] + ([f"{JOB_TYPE}-fbx"] if fmt == "fbx" else [])
    return {"features": features, "cpu_cores": 1, "ram_mb": 3072, "vram_mb": 0}


def queue_mesh_job(db: Session, settings, *, source: str, rel: str, base_rel: str, member: str, recursive: bool, name: str, category: str,
                   sha: str, batch_id: str | None, created_by: str, priority: int = 0, retry_of: str | None = None) -> Job:
    """One ``import.mesh`` job: a CPU worker downloads the mesh (with its sidecars) through the API, converts and validates it, and the
    normal completion path adds the Library version. ``base_rel`` is the folder shipped to the worker (relative to the source root)."""
    fmt = PurePosixPath(member).suffix.lower().lstrip(".")
    job = Job(batch_id=batch_id, asset_id=asset_id_for(source, rel), name=name[:120], job_type=JOB_TYPE, category=category,
              params={"source": source, "rel": rel, "base_rel": base_rel, "member": member, "recursive": recursive, "format": fmt,
                      "sha256": sha, "category": category},
              formats=["glb"], tags=["imported", source], priority=priority, requirements=requirements_for_import(fmt),
              max_attempts=settings.default_max_attempts, created_by=created_by, retry_of=retry_of)
    db.add(job)
    db.flush()
    emit_event(db, "job.created", job.id, name=job.name, batch_id=batch_id)
    return job


def job_input_files(settings, params: dict[str, Any]) -> tuple[Path, list[tuple[str, Path]]]:
    """What an ``import.mesh`` worker receives: ``(mesh path, [(tar member, path)])`` with ``mesh/<member>``, the sidecar files next to it
    (materials, buffers, textures: the item folder at any depth, or only the mesh's own folder for a mesh at the top of the import) and
    up to five thumbnail candidates as ``thumbs/NN.ext``. Raises SourceError when the job points outside its source."""
    base = resolve(settings, params["source"], params["base_rel"])
    src = (base / params["member"]).resolve()
    if base not in src.parents or not src.is_file() or src.is_symlink():
        raise SourceError("mesh not found in its source")
    out = [(f"mesh/{params['member']}", src)]
    if src.suffix.lower() != ".glb":
        budget = settings.import_max_mesh_mb * 4 * 1024 * 1024
        if params.get("recursive"):
            entries = walk_dir(base)
        else:  # a mesh at the top of the import: its own folder plus sub-folders that are not items of their own (no mesh inside)
            entries = [(p.name, p) for p in sorted(base.iterdir()) if p.is_file()]
            for d in sorted(x for x in base.iterdir() if x.is_dir() and not x.is_symlink() and not x.name.startswith(".")):
                inner = list(walk_dir(d))
                if not any(PurePosixPath(n).suffix.lower() in MESH_EXT for n, _ in inner):
                    entries += [(f"{d.name}/{n}", p) for n, p in inner]
        for n, p in entries:
            if PurePosixPath(n).suffix.lower() not in SIDECAR_EXT or _is_junk(n) or p.is_symlink():
                continue
            size = p.stat().st_size
            if size > budget:
                continue
            budget -= size
            out.append((f"mesh/{n}", p))
    thumbs_from = base if params.get("recursive") else src.parent
    for i, p in enumerate(thumbnail_candidates(thumbs_from)):
        out.append((f"thumbs/{i:02d}{p.suffix.lower()}", p))
    return src, out


FORMAT_RANK = {".glb": 0, ".gltf": 1, ".fbx": 2, ".obj": 3}  # the same mesh in several formats: import the best one only


def pick_meshes(meshes: list[tuple[str, Path]]) -> list[tuple[str, str, Path]]:
    """``(item, relative name, path)``: the item is the TOP-level sub-folder (meshes at any depth belong to it; a mesh right in the
    chosen folder is its own item). Of the same file name in several formats only the best is kept."""
    best: dict[tuple[str, str], tuple[str, Path]] = {}
    for n, p in meshes:
        item = n.split("/", 1)[0] if "/" in n else ""
        k = (item, PurePosixPath(n).stem.lower())
        if k not in best or FORMAT_RANK[p.suffix.lower()] < FORMAT_RANK[best[k][1].suffix.lower()]:
            best[k] = (n, p)
    return sorted(((item, n, p) for (item, _), (n, p) in best.items()), key=lambda x: x[1])


def import_meshes(db: Session, storage, settings, source: str, rel_root: str, folder: Path, progress: dict[str, Any], on_progress=None,
                  created_by: str = "", priority: int = 0, cancelled=None) -> None:
    """Every mesh under ``folder`` -> Library, named after its item (``Item``, or ``Item/file`` when an item has several meshes).
    When CPU workers advertise ``import.mesh`` the conversions become jobs spread over them (one batch, ``progress["import_batch"]``,
    saved at once so cancelling the shipment can find it); otherwise, and for FBX when no online worker has assimp, they run here one after
    the other. ``cancelled()`` is asked every 10 meshes: True stops the loop."""
    meshes = pick_meshes(mesh_files(folder))
    per_item: dict[str, int] = {}
    for item, _, _ in meshes:
        per_item[item] = per_item.get(item, 0) + 1
    progress.update(meshes_total=len(meshes), meshes_done=0, meshes_created=0, meshes_updated=0, meshes_unchanged=0, meshes_failed=0,
                    meshes_queued=0)
    notes = progress.setdefault("notes", [])
    feats = offload_features(db, settings) if meshes else set()
    batch_id: str | None = progress.get("import_batch")
    for i, (item, n, p) in enumerate(meshes, 1):
        label = item or folder.name or PurePosixPath(n).stem
        name = label if per_item[item] == 1 else f"{label}/{PurePosixPath(n).stem}"
        rel = str(PurePosixPath(rel_root) / n) if rel_root else n
        fmt = p.suffix.lower()
        try:
            if JOB_TYPE in feats and (fmt != ".fbx" or f"{JOB_TYPE}-fbx" in feats):
                if p.stat().st_size > settings.import_max_mesh_mb * 1024 * 1024:
                    raise ValueError(f"larger than {settings.import_max_mesh_mb} MB")
                sha = sha256_of(p)
                asset_id = asset_id_for(source, rel)
                if _unchanged(db, db.get(Asset, asset_id), sha):
                    progress["meshes_unchanged"] += 1
                elif db.scalar(select(Job.id).where(Job.asset_id == asset_id, Job.job_type == JOB_TYPE,
                                                    Job.status.in_(("queued", "running"))).limit(1)) is None:
                    if batch_id is None:
                        batch = Batch(name=f"Importação: {folder.name or source}"[:160], spec={"kind": JOB_TYPE, "source": source, "path": rel_root},
                                      created_by=created_by)
                        db.add(batch)
                        db.flush()
                        batch_id = progress["import_batch"] = batch.id
                        if on_progress:
                            on_progress(progress)  # commits the batch and records it on the shipment before any job is queued
                    base_rel = str(PurePosixPath(rel_root) / item) if item and rel_root else (item or rel_root)
                    queue_mesh_job(db, settings, source=source, rel=rel, base_rel=base_rel, member=n.split("/", 1)[1] if item else n,
                                   recursive=bool(item), name=name, category="", sha=sha, batch_id=batch_id, created_by=created_by,
                                   priority=priority)
                    db.commit()
                    progress["meshes_queued"] += 1
                else:
                    progress["meshes_queued"] += 1  # the same file is already waiting for (or inside) a worker
            else:
                progress[f"meshes_{import_mesh(db, storage, settings, source, rel, p, name[:160], item_dir=folder / item if item else folder)}"] += 1
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            db.rollback()
            progress["meshes_failed"] += 1
            if len(notes) < 30:
                notes.append(f"{n}: {str(exc)[:200]}")
        progress["meshes_done"] = i
        if on_progress and (i % 10 == 0 or i == len(meshes)):
            on_progress(progress)
        if cancelled and i % 10 == 0 and cancelled():
            return
