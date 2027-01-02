"""What an ``agent.object`` job delivers, without Blender: every file must be one that the API takes."""

from __future__ import annotations

import json

import numpy as np
import pytest
import trimesh
from assetforge_api.storage import validate_relative
from assetforge_contract import ObjectParams
from assetforge_export import object_measure, object_pipeline
from PIL import Image


@pytest.mark.parametrize("outline", [None, np.ones((4, 4), np.float32)])
def test_the_api_takes_every_delivered_file(tmp_path, outline):
    box = trimesh.creation.box((0.2, 0.1, 0.3))
    box.apply_translation((0, 0.05, 0))
    (tmp_path / "model.glb").write_bytes(box.export(file_type="glb"))
    views = [tmp_path / f"{name}.png" for name in object_pipeline.VIEWS]
    for view in views:
        Image.new("RGBA", (8, 8)).save(view)
    found = object_measure.measure(tmp_path / "model.glb")
    best = object_pipeline.Round("box('a', (1, 1, 1))", tmp_path / "model.glb", views[1], found["triangles"], tuple(found["size"]), "", views, (0.0, 0.0),
                                 found["validation"], score=7.0)
    job = {"asset_id": "ast_0123456789", "name": "Box", "version": 1}
    result = object_pipeline._deliver(job, ObjectParams(reference_ids=["ref_0123456789ab"]), tmp_path / "out", [best], best, 8.0, ["m"], False, outline,
                                      lambda *_, **__: None)
    names = {f["name"] for f in result["files"]}
    assert names >= {"model.glb", "thumbnail.png", "manifest.json", "validation.json", "agent/script.json", "agent/history.json"}
    assert all(validate_relative(name) for name in names)
    assert json.loads((tmp_path / "out/agent/script.json").read_text())["code"] == best.code

@pytest.mark.parametrize(("left", "projected"), [(1000, True), (999, True), (900, False), (1001, False)])
def test_a_double_face_does_not_cost_the_picture(tmp_path, monkeypatch, left, projected):
    picture, model = tmp_path / "picture.png", tmp_path / "model.glb"
    cutout = Image.new("RGBA", (64, 64))
    cutout.paste((200, 90, 30, 255), (16, 16, 48, 48))
    cutout.save(picture)
    model.write_bytes(b"glb")
    shop = object_pipeline.Workshop(tmp_path / "work", "blender", 10_000, 1, 10.0, size=8, samples=1)
    monkeypatch.setattr(shop, "_blender", lambda *_: None)
    monkeypatch.setattr(shop, "_measure", lambda *_: {"triangles": left, "validation": {"passed": True}})
    monkeypatch.setattr(shop, "_render", lambda *_: [tmp_path / f"{name}.png" for name in object_pipeline.VIEWS])
    best = object_pipeline.Round("", model, model, 1000, (1, 1, 1), "", [], (0.0, 0.0), {})
    assert shop.project(best, picture) is projected
    assert best.triangles == (left if projected else 1000)
    assert (best.model != model) is projected
