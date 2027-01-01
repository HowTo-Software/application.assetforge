"""``agent.object`` with real Blender in the real sandbox and a scripted AI: write, repair, render, correct, deliver the best round."""

from __future__ import annotations

import base64
import json

import pytest
from assetforge_export import object_pipeline, sandbox
from assetforge_export.object_pipeline import run_object_job
from assetforge_export.pipeline import PipelineError
from assetforge_validation.glb_checks import read_glb_json
from PIL import Image

from test_blender_engine import _blender

pytestmark = pytest.mark.blender

MUG = """red = mat("red", "#b3261e", roughness=0.35)
lathe("cup", [(0, 0), (0.038, 0), (0.041, 0.004), (0.041, 0.095), (0.037, 0.095), (0.036, 0.006), (0, 0.006)], (0, 0, 0), red)
tube("handle", [(0.038, 0, 0.078), (0.068, 0, 0.080), (0.072, 0, 0.045), (0.060, 0, 0.022), (0.038, 0, 0.020)], 0.0055, red)"""
PLATE = 'plate("blade", [(-0.1, 0), (0.1, 0), (0.1, 0.1), (0, 0.16), (-0.1, 0.1)], 0.01, material=mat("steel", "#888888", metallic=1))'


@pytest.fixture(scope="module")
def blender():
    found = _blender()
    if not found or not sandbox.available():
        pytest.skip("needs Blender (BLENDER_BIN) and a kernel with Landlock")
    return found


def job(**params):
    return dict(asset_id="ast_object00001", name="Caneca", version=1, job_id="job_object", job_type="agent.object", formats=["glb"],
                params={"reference_ids": ["ref_0123456789ab"], "max_iterations": 2, "target_score": 9, **params})


class Ai:
    """Answers with the given scripts and scores, in order."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, body):
        self.asked.append(body)
        return {"data": {"camera_around": 0, "camera_above": 20, "issues": ["too plain"], **self.answers.pop(0)}, "provider": "fake", "model": "m"}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(object_pipeline, "RENDER_SIZE", 96)
    monkeypatch.setattr(object_pipeline, "RENDER_SAMPLES", 2)


def test_errors_go_back_to_the_ai_and_the_best_round_is_delivered(blender, tmp_path):
    ai = Ai({"code": "box('a', (1, 1, 1))\nundefined_thing()"}, {"code": MUG}, {"score": 7, "code": PLATE}, {"score": 4, "code": MUG}, {"score": 5, "code": ""})
    result = run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    assert [a["task"] for a in ai.asked] == ["object_code", "object_code", "object_review", "object_review", "object_review"]
    assert "NameError" in ai.asked[1]["error"] and "line 2" in ai.asked[1]["error"]
    renders = [base64.b64decode(r) for r in ai.asked[2]["renders_b64"]]
    assert len(renders) == 3 and all(r.startswith(b"\x89PNG") for r in renders)
    out = tmp_path / "out"
    assert (out / "agent/asset.py").read_text() == MUG and json.loads((out / "agent/history.json").read_text())["best_score"] == 7
    width, height, depth = result["manifest"]["dimensions_m"]
    assert height == pytest.approx(0.095, abs=0.002) and depth == pytest.approx(0.082, abs=0.002) and width > depth
    assert result["validation"]["passed"] and any(c["name"] == "likeness" and c["status"] == "warn" for c in result["validation"]["checks"])
    assert {f["name"] for f in result["files"]} >= {"model.glb", "thumbnail.png", "manifest.json", "validation.json", "agent/iter0/reference.png"}


def test_the_triangle_limit_is_kept(blender, tmp_path):
    ai = Ai({"code": 'blob("ball", (1, 1, 1), detail=5, material=mat("m", "#ffffff"))'}, {"score": 9.5, "code": ""})
    result = run_object_job(job(polygon_budget=500), tmp_path, lambda e: None, ai, blender_bin=blender)
    assert 200 < result["triangle_count"] <= 500 and "were reduced" in ai.asked[1]["facts"]


def test_a_glb_that_points_to_other_files_is_refused(blender, tmp_path):
    """The script runs in the process that writes the GLB, so it could replace it after the export."""
    swap = """import bpy, pathlib
box("a", (1, 1, 1))
def swap(*_):
    f = pathlib.Path("model.glb"); raw = f.read_bytes(); n = int.from_bytes(raw[12:16], "little")
    text = raw[20:20 + n].replace(b'"byteLength"', b'"uri":"/etc/passwd","byteLength"', 1).rstrip(); text += b" " * (-len(text) % 4)
    body = len(text).to_bytes(4, "little") + b"JSON" + text + raw[20 + n:]
    f.write_bytes(b"glTF" + (2).to_bytes(4, "little") + (12 + len(body)).to_bytes(4, "little") + body)
real = bpy.ops.export_scene.gltf
class Ops:
    def gltf(self, **k): real(**k); swap()
bpy.ops.export_scene = Ops()"""
    ai = Ai(*[{"code": swap}] * 3)
    with pytest.raises(PipelineError, match="points to other files|could not write a script"):
        run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)


def test_the_model_is_one_mesh_on_the_ground(blender, tmp_path):
    ai = Ai({"code": 'box("a", (0.1, 0.1, 0.1), (5, 5, 5)); box("b", (0.1, 0.1, 0.1), (5.05, 5, 5))\nbpy.ops.object.camera_add()'}, {"score": 9.5, "code": ""})
    run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    doc, _ = read_glb_json(tmp_path / "out/model.glb")
    assert len(doc["meshes"]) == 1 and "cameras" not in doc


def test_a_cut_out_picture_is_projected_onto_the_side_it_shows(blender, tmp_path):
    cut_out = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    cut_out.paste("#00ff00", (50, 50, 150, 250))
    cut_out.paste("#0000ff", (150, 50, 250, 250))
    cut_out.save(tmp_path / "picture.png")
    ai = Ai({"code": 'box("a", (0.2, 0.2, 0.2), material=mat("m", "#ff0000"))', "camera_above": 15}, {"score": 9.5, "code": ""})
    result = run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    assert result["manifest"]["generation_params"]["picture_projected"] is True and result["validation"]["metrics"]["gltf_images"] == 1
    front = Image.open(tmp_path / "out/thumbnail.png").convert("RGB")
    colours = {max("rgb", key=lambda c: p["rgb".index(c)]) for p in zip(*[iter(front.tobytes())] * 3, strict=True) if max(p) - min(p) > 60}
    assert colours == {"r", "g", "b"}  # the picture on the front, the plain material on the side


def test_a_sandbox_that_does_not_start_is_not_blamed_on_the_script(blender, tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "command", lambda *_: ["python", "/nowhere/sandbox.py"])
    ai = Ai({"code": MUG})
    with pytest.raises(RuntimeError, match="sandbox did not start"):  # the worker retries it; the AI is not asked again
        run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    assert len(ai.asked) == 1
