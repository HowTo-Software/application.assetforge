"""Import from read-only source folders (for example a NAS share mounted into the API container).

Every picture under the chosen folder (texture maps excluded) becomes its own Hank Assets item (read by the LiteLLM vision model,
then queued for 3D) and every finished mesh (.glb, .gltf, .obj, .fbx) goes straight into the Library as an asset, named after its
top-level folder. Nothing is ever written
to the source: meshes are converted to GLB into the AssetForge storage. A re-import skips meshes whose file did not change and
adds a new version when it did.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .archives import _PREFERRED, IMAGE_EXT, _is_junk, is_texture, walk_dir
from .models import Asset, AssetVersion
from .services import emit_event

log = logging.getLogger("assetforge.folder_import")

MESH_EXT = {".glb", ".gltf", ".obj", ".fbx"}
GENERATOR_ID = "import.folder"


class SourceError(ValueError):
    """A source or path that cannot be used (the message is safe to show)."""


def sources(settings) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for part in (settings.import_sources or "").split(","):
        name, sep, path = part.strip().partition("=")
        if sep and name.strip() and path.strip():
            out[name.strip()] = Path(path.strip())
    return out


def resolve(settings, source: str, rel: str = "") -> Path:
    """The folder ``rel`` inside ``source``; refuses anything that would leave the source (``..``, absolute paths, links)."""
    roots = sources(settings)
    if source not in roots:
        raise SourceError(f"unknown import source {source!r}")
    root = roots[source].resolve()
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


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_glb(src: Path, out: Path, timeout_s: int = 600) -> None:
    """Any supported mesh -> a self-contained GLB. OBJ/glTF through trimesh (materials and textures next to the file are kept),
    FBX through the assimp command line (installed in the central image). Raises ValueError with a readable reason."""
    ext = src.suffix.lower()
    if ext == ".glb":
        shutil.copyfile(src, out)
        return
    if ext in (".obj", ".gltf"):
        import trimesh

        try:
            scene = trimesh.load(str(src), force="scene")
            data = scene.export(file_type="glb")
        except Exception as exc:  # noqa: BLE001 - any loader error means "cannot convert this file"
            raise ValueError(f"could not convert {src.name}: {type(exc).__name__}: {str(exc)[:160]}") from exc
        out.write_bytes(data)
        return
    if ext == ".fbx":
        if shutil.which("assimp") is None:
            raise ValueError("FBX needs the assimp command (assimp-utils) in the API image")
        proc = subprocess.run(["assimp", "export", str(src), str(out), "-fglb2"], capture_output=True, text=True, timeout=timeout_s)
        if proc.returncode != 0 or not out.is_file():
            raise ValueError(f"assimp could not convert {src.name}: {(proc.stderr or proc.stdout).strip()[-200:]}")
        return
    raise ValueError(f"unsupported mesh format {ext}")


def _thumbnail(folder: Path, out: Path) -> None:
    """The item's own picture (any depth, never a texture map) as the Library thumbnail; a neutral square otherwise."""
    from PIL import Image

    key = folder.name.lower()
    pics = [(n, p) for n, p in walk_dir(folder) if PurePosixPath(n).suffix.lower() in IMAGE_EXT and not is_texture(n)]
    pics.sort(key=lambda np_: (0 if PurePosixPath(np_[0]).stem.lower() == key else 1 if any(w in PurePosixPath(np_[0]).stem.lower() for w in _PREFERRED) else 2,
                               np_[0].count("/"), np_[0]))
    for _, p in pics[:5]:
        try:
            with Image.open(p) as im:
                im = im.convert("RGBA")
                im.thumbnail((512, 512))
                im.save(out, "PNG")
                return
        except Exception:  # noqa: BLE001 - an unreadable picture just means "try the next one"
            continue
    Image.new("RGBA", (256, 256), (40, 42, 48, 255)).save(out, "PNG")


def import_mesh(db: Session, storage, settings, source: str, rel: str, src: Path, name: str, category: str = "", item_dir: Path | None = None) -> str:
    """One mesh file -> a Library asset version. Returns "created", "updated" or "unchanged". Raises ValueError when the file
    cannot be used (too big, cannot be converted, broken GLB)."""
    from assetforge_validation.glb_checks import validate_glb

    if src.stat().st_size > settings.import_max_mesh_mb * 1024 * 1024:
        raise ValueError(f"larger than {settings.import_max_mesh_mb} MB")
    sha = _sha(src)
    asset_id = asset_id_for(source, rel)
    asset = db.get(Asset, asset_id)
    if asset is not None:
        current = db.scalar(select(AssetVersion).where(AssetVersion.asset_id == asset_id, AssetVersion.version == asset.current_version))
        if current is not None and (current.manifest.get("source") or {}).get("sha256") == sha:
            return "unchanged"
    version = (asset.current_version if asset else 0) + 1
    work = storage.staging / f"import-{uuid.uuid4().hex[:12]}"
    work.mkdir(parents=True)
    try:
        model = work / "model.glb"
        to_glb(src, model)
        report = validate_glb(model, require_bottom_center=False)
        if not any(c.name == "reload_trimesh" and c.status == "pass" for c in report.checks):
            raise ValueError("the converted GLB has no readable geometry")
        _thumbnail(item_dir or src.parent, work / "thumbnail.png")
        if src.suffix.lower() == ".fbx":
            shutil.copyfile(src, work / f"source{src.suffix.lower()}")  # the original FBX stays downloadable next to the GLB
        manifest = {"asset_id": asset_id, "version": version, "name": name, "category": category, "generator_id": GENERATOR_ID,
                    "triangle_count": int(report.metrics.get("glb_triangles", 0) or 0),
                    "source": {"source": source, "path": rel, "file": src.name, "format": src.suffix.lower().lstrip("."), "sha256": sha}}
        (work / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        validation = report.model_dump()
        (work / "validation.json").write_text(json.dumps(validation, indent=2), encoding="utf-8")
        files = [{"name": p.name, "size": p.stat().st_size, "sha256": _sha(p)} for p in sorted(work.iterdir())]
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


def import_meshes(db: Session, storage, settings, source: str, rel_root: str, folder: Path, progress: dict[str, Any], on_progress=None) -> None:
    """Every mesh under ``folder`` -> Library, named after its item (``Item``, or ``Item/file`` when an item has several meshes)."""
    meshes = pick_meshes(mesh_files(folder))
    per_item: dict[str, int] = {}
    for item, _, _ in meshes:
        per_item[item] = per_item.get(item, 0) + 1
    progress.update(meshes_total=len(meshes), meshes_done=0, meshes_created=0, meshes_updated=0, meshes_unchanged=0, meshes_failed=0)
    notes = progress.setdefault("notes", [])
    for i, (item, n, p) in enumerate(meshes, 1):
        label = item or folder.name or PurePosixPath(n).stem
        name = label if per_item[item] == 1 else f"{label}/{PurePosixPath(n).stem}"
        rel = str(PurePosixPath(rel_root) / n) if rel_root else n
        try:
            progress[f"meshes_{import_mesh(db, storage, settings, source, rel, p, name[:160], item_dir=folder / item if item else folder)}"] += 1
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            db.rollback()
            progress["meshes_failed"] += 1
            if len(notes) < 30:
                notes.append(f"{n}: {str(exc)[:200]}")
        progress["meshes_done"] = i
        if on_progress and (i % 10 == 0 or i == len(meshes)):
            on_progress(progress)
