"""The reconstruction job delivers the light model, not the engine's dense mesh."""

import json

import numpy as np
import pytest
import trimesh
from PIL import Image

pytest.importorskip("fast_simplification")
pytest.importorskip("xatlas")
pytest.importorskip("scipy")

from assetforge_worker import engine_job  # noqa: E402


def write_master(path, subdivisions=6):
    mesh = trimesh.creation.icosphere(subdivisions=subdivisions, radius=0.5)
    v = mesh.vertices
    uv = np.stack([(np.arctan2(v[:, 2], v[:, 0]) / (2 * np.pi)) % 1.0, (v[:, 1] + 0.5)], 1)
    texture = np.full((128, 128, 3), (40, 160, 60), np.uint8)
    mesh.visual = trimesh.visual.TextureVisuals(uv=uv, material=trimesh.visual.material.PBRMaterial(baseColorTexture=Image.fromarray(texture)))
    trimesh.Scene(mesh).export(path, file_type="glb")
    return len(mesh.faces)


def run(tmp_path, monkeypatch, **extra):
    master_faces = {}

    def fake_execute(work, params, views, model, threads, emit):
        master_faces["n"] = write_master(model)
        return {"effective_resolution": 512, "wall_seconds": 1.0}

    monkeypatch.setattr(engine_job, "execute", fake_execute)
    events = []
    job = {"asset_id": "ast_0123456789", "name": "esfera", "version": 1,
           "params": {"engine": "trellis2-gguf", "references": {"front": "ref_0123456789ab"}, **extra}}
    work = tmp_path / "work"
    work.mkdir(parents=True)
    result = engine_job.run_reconstruction(job, work, events.append, 2)
    return work, result, events, master_faces["n"]


def test_default_job_delivers_at_most_ten_thousand_triangles(tmp_path, monkeypatch):
    work, result, events, master = run(tmp_path, monkeypatch)
    out = work / "out"
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert master > 50_000
    assert manifest["triangle_count"] <= 10_000 and manifest["triangle_budget"][1] == 10_000
    assert manifest["generation_params"]["low_poly"]["source_triangles"] == master
    assert not (out / "master.glb").exists() and not (work / "master.glb").exists()  # the dense mesh is not shipped
    assert (out / "model.glb").stat().st_size < 12 * 1024 * 1024
    assert result["validation"]["passed"]
    assert ("lowpoly", "done") in {(e["name"], e["status"]) for e in events if e.get("type") == "stage"}
    colour = np.asarray(Image.open(out / "thumbnail.png").convert("RGB")).reshape(-1, 3)
    assert (colour[:, 1] > colour[:, 0] + 30).sum() > 1000  # a green sphere, not grey dots


def test_budget_zero_keeps_the_engine_mesh_and_keep_master_ships_it(tmp_path, monkeypatch):
    work, _, _, master = run(tmp_path / "a", monkeypatch, polygon_budget=0)
    assert json.loads((work / "out/manifest.json").read_text())["triangle_count"] == master
    work, _, _, _ = run(tmp_path / "b", monkeypatch, polygon_budget=3000, keep_master=True)
    manifest = json.loads((work / "out/manifest.json").read_text())
    assert manifest["triangle_count"] <= 3000 and (work / "out/master.glb").is_file()
    assert any(f["name"] == "master.glb" for f in manifest["files"])
