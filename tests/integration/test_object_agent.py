"""``agent.object`` with real Blender in the real sandbox and a scripted AI: write, repair, render, correct, deliver the best round."""

from __future__ import annotations

import base64
import json

import numpy as np
import pytest
from assetforge_api.storage import validate_relative
from assetforge_export import object_pipeline, sandbox
from assetforge_export.object_pipeline import run_object_job
from assetforge_validation.glb_checks import read_glb_json
from assetforge_vision import llm_object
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
    assert json.loads((out / "agent/script.json").read_text()) == {"code": MUG, "outline": None} and json.loads((out / "agent/history.json").read_text())["best_score"] == 7
    width, height, depth = result["manifest"]["dimensions_m"]
    assert height == pytest.approx(0.095, abs=0.002) and depth == pytest.approx(0.082, abs=0.002) and width > depth
    assert result["validation"]["passed"] and any(c["name"] == "likeness" and c["status"] == "warn" for c in result["validation"]["checks"])
    for file in result["files"]:
        validate_relative(file["name"])  # the API refuses every other name and type
    assert {f["name"] for f in result["files"]} >= {"model.glb", "thumbnail.png", "manifest.json", "validation.json", "agent/iter0/reference.png"}


def test_the_triangle_limit_is_kept(blender, tmp_path):
    ai = Ai({"code": 'blob("ball", (1, 1, 1), detail=5, material=mat("m", "#ffffff"))'}, {"score": 9.5, "code": ""})
    result = run_object_job(job(polygon_budget=500), tmp_path, lambda e: None, ai, blender_bin=blender)
    assert 200 < result["triangle_count"] <= 500 and "were reduced" in ai.asked[1]["facts"]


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


def test_a_part_is_cut_out_of_the_outline_of_the_picture(blender, tmp_path):
    cut_out = Image.new("RGBA", (300, 400), (0, 0, 0, 0))
    cut_out.paste("#00ff00", (50, 50, 250, 150))  # a wide head on a narrow handle
    cut_out.paste("#00ff00", (130, 150, 170, 350))
    cut_out.save(tmp_path / "picture.png")
    code = 'm = mat("m", "#ff0000")\ncut("head", 0.3, 0.04, z=(0.6, 1), edge=0, material=m)\ncut("handle", 0.3, 0.02, z=(0, 0.7), material=m)'
    ai = Ai({"code": code, "camera_above": 0}, {"score": 9.5, "code": ""})
    result = run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    kept = json.loads((tmp_path / "out/agent/script.json").read_text())
    assert kept["code"] == code and len(kept["outline"]) == 74
    width, height, depth = result["manifest"]["dimensions_m"]
    assert (width, height, depth) == pytest.approx((0.2, 0.3, 0.04), abs=0.006)
    render = tmp_path / "render.png"
    render.write_bytes(base64.b64decode(ai.asked[1]["renders_b64"][0]))
    assert llm_object.outline_match((tmp_path / "picture.png").read_bytes(), render.read_bytes()) > 0.93


def test_corners_that_only_touch_are_not_joined(blender, tmp_path):
    import trimesh

    outline = np.zeros((22, 22), np.float32)
    outline[3:11, 3:11] = outline[11:19, 11:19] = 0.6  # two squares that meet in one point
    made = object_pipeline.Workshop(tmp_path, blender, 10_000, 2, 60, size=32, samples=1, outline=outline).build('cut("a", 1, 0.1, edge=0)', (0, 0))
    mesh = trimesh.load(made.model, force="mesh")
    mesh.merge_vertices(merge_norm=True, merge_tex=True)
    assert mesh.is_watertight and mesh.euler_number == 4  # two separate solids


def test_a_review_that_fails_keeps_the_rounds_before_it(blender, tmp_path):
    ai = Ai({"code": MUG}, {"score": 5, "code": PLATE})

    def limited(body):
        if not ai.answers:
            raise object_pipeline.PipelineError("too long")
        return ai(body)

    run_object_job(job(), tmp_path, lambda e: None, limited, blender_bin=blender)
    assert json.loads((tmp_path / "out/agent/script.json").read_text())["code"] == MUG


def test_the_rounds_go_on_until_the_best_one_is_good(blender, tmp_path):
    ai, outlines = Ai({"code": MUG}, {"score": 7.8, "code": PLATE}, {"score": 7.5, "code": MUG}, {"score": 5, "code": ""}), iter([None, 0.4, 0.95, 0.5])
    run_object_job(job(), tmp_path, lambda e: None, lambda body: {**ai(body), "outline_match": next(outlines)}, blender_bin=blender)
    assert len(ai.asked) == 4  # the second round has the better outline, but the first one is the one to deliver


def test_a_good_outline_ends_the_rounds(blender, tmp_path):
    ai = Ai({"code": MUG}, {"score": 6, "code": PLATE}, {"score": 6.5, "code": PLATE}, {"score": 5, "code": MUG})
    answers = iter([None, 0.95, 0.5])

    def measured(body):
        return {**ai(body), "outline_match": next(answers)}

    run_object_job(job(), tmp_path, lambda e: None, measured, blender_bin=blender)
    assert len(ai.asked) == 2  # 95% of the outline and 6 of 10 is enough, although the goal is 9


def test_neighbouring_cuts_leave_no_seam(blender, tmp_path):
    outline = np.pad(np.ones((72, 40), np.float32), 1)
    shop = object_pipeline.Workshop(tmp_path, blender, 10_000, 2, 60, size=128, samples=2, outline=outline)
    made = shop.build('m = mat("m", "#ffffff")\nfor n, z in (("a", (0.5, 1)), ("b", (0, 0.5))): cut(n, 1, 0.1, z=z, edge=0, material=m)', (0, 0))
    column = [Image.open(made.views[0]).convert("RGB").getpixel((64, y))[0] for y in range(40, 90)]
    assert max(column) - min(column) < 40


def test_cut_needs_a_cut_out(blender, tmp_path):
    ai = Ai({"code": 'cut("a", 1, 0.1)'}, {"code": MUG}, {"score": 9.5, "code": ""})
    run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    assert "needs a cut-out picture" in ai.asked[1]["error"]


def test_a_model_without_materials_shows_the_picture_only_where_it_was_taken(blender, tmp_path):
    cut_out = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    cut_out.paste("#00ff00", (50, 50, 250, 250))
    cut_out.save(tmp_path / "picture.png")
    ai = Ai({"code": 'box("a", (0.2, 0.2, 0.2))', "camera_above": 15}, {"score": 9.5, "code": ""})
    run_object_job(job(), tmp_path, lambda e: None, ai, blender_bin=blender)
    front = Image.open(tmp_path / "out/thumbnail.png").convert("RGB").tobytes()
    pixels = list(zip(*[iter(front)] * 3, strict=True))
    assert any(g > r + 60 for r, g, _ in pixels) and any(max(p) - min(p) < 20 and 30 < p[0] < 220 for p in pixels)


def test_a_closed_lathe_has_no_seam(blender, tmp_path):
    import trimesh

    shop = object_pipeline.Workshop(tmp_path, blender, 10_000, 2, 60, size=32, samples=1)
    ring = shop.build('lathe("ring", [(0.03, 0), (0.05, 0), (0.05, 0.02), (0.03, 0.02), (0.03, 0)])', (0, 0))
    mesh = trimesh.load(ring.model, force="mesh")
    mesh.merge_vertices(merge_norm=True, merge_tex=True)
    assert mesh.is_watertight


def test_this_worker_is_ready(blender):
    assert object_pipeline.ready(blender)
