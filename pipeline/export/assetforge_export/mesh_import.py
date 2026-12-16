"""Mesh import: one source mesh (.glb/.gltf/.obj/.fbx) -> the files of a Library asset version.

Shared by the API (folder imports done in its own process) and by CPU workers (``import.mesh`` jobs, so the conversion of a big import
is spread over every worker instead of running one mesh at a time on the central node). Nothing here touches the database.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tarfile
from pathlib import Path
from typing import Any, Callable

GENERATOR_ID = "import.folder"
JOB_TYPE = "import.mesh"
MESH_EXT = {".glb", ".gltf", ".obj", ".fbx"}
# files a mesh may reference next to it (materials, buffers, textures); shipped to the worker with the mesh
SIDECAR_EXT = {".mtl", ".bin", ".png", ".jpg", ".jpeg", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".ktx2", ".dds", ".gif"}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_glb(src: Path, out: Path, timeout_s: int = 600) -> None:
    """Any supported mesh -> a self-contained GLB. OBJ/glTF through trimesh (materials and textures next to the file are kept),
    FBX through the assimp command line. Raises ValueError with a readable reason."""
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
            raise ValueError("FBX needs the assimp command (assimp-utils)")
        proc = subprocess.run(["assimp", "export", str(src), str(out), "-fglb2"], capture_output=True, text=True, timeout=timeout_s)
        if proc.returncode != 0 or not out.is_file():
            raise ValueError(f"assimp could not convert {src.name}: {(proc.stderr or proc.stdout).strip()[-200:]}")
        return
    raise ValueError(f"unsupported mesh format {ext}")


def write_thumbnail(candidates: list[Path], out: Path) -> None:
    """The first readable picture of ``candidates`` (best first) as a 512 px PNG; a neutral square when none can be read."""
    from PIL import Image

    for p in candidates[:5]:
        try:
            with Image.open(p) as im:
                im = im.convert("RGBA")
                im.thumbnail((512, 512))
                im.save(out, "PNG")
                return
        except Exception:  # noqa: BLE001 - an unreadable picture just means "try the next one"
            continue
    Image.new("RGBA", (256, 256), (40, 42, 48, 255)).save(out, "PNG")


def build_version(src: Path, work: Path, *, asset_id: str, version: int, name: str, category: str, source: str, rel: str,
                  sha: str, thumbnails: list[Path]) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Write model.glb, thumbnail.png, manifest.json, validation.json (and source.fbx for FBX) into ``work``.
    Returns (manifest, validation, files). Raises ValueError when the mesh cannot be used."""
    from assetforge_validation.glb_checks import validate_glb

    work.mkdir(parents=True, exist_ok=True)
    model = work / "model.glb"
    to_glb(src, model)
    report = validate_glb(model, require_bottom_center=False)
    if not any(c.name == "reload_trimesh" and c.status == "pass" for c in report.checks):
        raise ValueError("the converted GLB has no readable geometry")
    write_thumbnail(thumbnails, work / "thumbnail.png")
    if src.suffix.lower() == ".fbx":
        shutil.copyfile(src, work / "source.fbx")  # the original FBX stays downloadable next to the GLB
    manifest = {"asset_id": asset_id, "version": version, "name": name, "category": category, "generator_id": GENERATOR_ID,
                "triangle_count": int(report.metrics.get("glb_triangles", 0) or 0),
                "source": {"source": source, "path": rel, "file": src.name, "format": src.suffix.lower().lstrip("."), "sha256": sha}}
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    validation = report.model_dump()
    (work / "validation.json").write_text(json.dumps(validation, indent=2), encoding="utf-8")
    files = [{"name": p.name, "size": p.stat().st_size, "sha256": sha256_of(p)} for p in sorted(work.iterdir()) if p.is_file()]
    return manifest, validation, files


def run_import_job(job: dict, workdir: Path, emit: Callable[[dict], None]) -> dict:
    """Worker side of ``import.mesh``: ``workdir/input.tar`` (downloaded by the agent: ``mesh/<member>`` + sidecars, ``thumbs/*``)
    -> ``workdir/out`` + the result for the completion call. ValueError = the mesh cannot be used (not retried)."""
    p = job["params"]
    inp = workdir / "input"
    emit({"type": "stage", "name": "fetch", "status": "start"})
    with tarfile.open(workdir / "input.tar") as tar:
        tar.extractall(inp, filter="data")  # refuses absolute paths, "..", links outside and special files
    (workdir / "input.tar").unlink()
    src = (inp / "mesh" / p["member"]).resolve()
    if inp.resolve() not in src.parents or not src.is_file():
        raise ValueError(f"mesh {p['member']} missing from the job input")
    thumbs = sorted((inp / "thumbs").glob("*")) if (inp / "thumbs").is_dir() else []
    emit({"type": "stage", "name": "fetch", "status": "done"})
    emit({"type": "stage", "name": "convert", "status": "start"})
    manifest, validation, files = build_version(src, workdir / "out", asset_id=job["asset_id"], version=job["version"], name=job["name"],
                                                category=p.get("category", ""), source=p["source"], rel=p["rel"], sha=sha256_of(src),
                                                thumbnails=thumbs)
    emit({"type": "stage", "name": "convert", "status": "done", "detail": f"{manifest['triangle_count']} triângulos"})
    return {"files": files, "validation": validation, "engine": "import", "manifest": manifest}


IMPORT_PLAN = [("fetch", 1), ("convert", 4)]
