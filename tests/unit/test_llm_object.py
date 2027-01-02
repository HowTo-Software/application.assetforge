"""Prompts and measurements of ``agent.object``."""

from __future__ import annotations

import io
import json
import struct

import pytest
from assetforge_vision import llm_object
from PIL import Image, ImageDraw


def picture(box, size=(200, 400), mode="RGBA") -> bytes:
    image = Image.new(mode, size, (0, 0, 0, 0) if mode == "RGBA" else "white")
    ImageDraw.Draw(image).rectangle(box, fill="#aa3311")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize("code, reason", [
    ("import os", "import of 'os'"), ("from subprocess import run", "import of 'subprocess'"), ("open('x')", "open is not allowed"),
    ("().__class__.__base__", "__base__ is not allowed"), ("box(", "SyntaxError"), ("#" * (llm_object.MAX_CODE + 1), "longer than"),
])
def test_scripts_that_are_not_run(code, reason):
    assert reason in llm_object.check_code(code)


def test_a_normal_script_is_run():
    assert llm_object.check_code("import math\nfrom mathutils import Vector\nbox('a', (1, 1, math.pi), material=mat('m', '#ffffff'))") == ""


def test_outline_and_colours_are_measured_in_a_cut_out():
    text = llm_object.measure(picture((50, 100, 99, 299)), rows=4)
    assert "width : height = 0.250 : 1" in text and "z 0.12: -0.125..+0.125" in text and "#aa3311 100%" in text
    assert llm_object.measure(picture((50, 100, 99, 299), mode="RGB")) == ""  # with a background there is nothing exact to say


def test_the_outline_grid_keeps_proportions_and_thin_lines():
    wide = llm_object.outline_grid(picture((0, 0, 1599, 199), (1700, 300)))
    assert (wide.shape[1] - 3) / (wide.shape[0] - 3) == pytest.approx(8, rel=0.1)
    image = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((0, 0, 999, 999), outline="#aa3311", width=2)
    out = io.BytesIO()
    image.save(out, "PNG")
    frame = llm_object.outline_grid(out.getvalue())
    assert (frame[1, 1:-1] > 0.5).all() and (frame[1:-1, 1] > 0.5).all() and frame[30, 30] == 0


def test_the_advice_to_add_no_parts_is_only_for_cuts():
    for code, advice in (('cut("a", 1, 0.1)', True), ('box("a", (1, 1, 1))', False)):
        assert ("add no parts" in llm_object.review_prompt(1, 3, 1000, code, "", "measured", "overlap 95%")) is advice


def test_the_outline_of_wide_things_is_compared_too():
    assert llm_object.outline_match(picture((0, 0, 999, 199), (1000, 400)), picture((0, 0, 999, 99), (1000, 400))) == pytest.approx(0.5, abs=0.02)


def test_projected_colours_reach_past_the_edge_also_for_a_translucent_cut_out():
    for alpha in (255, 150):
        image = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        image.paste((200, 40, 20, alpha), (50, 50, 100, 150))
        image.paste((200, 40, 20, alpha), (100, 50, 150, 100))
        out = io.BytesIO()
        image.save(out, "PNG")
        projected = llm_object.projection(out.getvalue())
        assert projected.size == (100, 100) and all(abs(c - w) < 3 for c, w in zip(projected.getpixel((80, 80)), (200, 40, 20), strict=True))
    assert llm_object.projection(picture((50, 100, 99, 299), mode="RGB")) is None


@pytest.mark.parametrize("document, reason", [
    ([], "no glTF document"), ({"buffers": {}}, "broken GLB: buffers"), ({"images": ["x"]}, "broken GLB: images"),
    ({"buffers": [{"byteLength": 4, "uri": "/etc/passwd"}]}, "points to other files"), ({"buffers": [{"byteLength": 4}]}, ""),
])
def test_only_a_glb_that_is_complete_in_itself_is_read(tmp_path, document, reason):
    from assetforge_export import object_measure

    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text
    (tmp_path / "model.glb").write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)
    assert reason in object_measure.problem(tmp_path / "model.glb") and bool(object_measure.problem(tmp_path / "model.glb")) is bool(reason)


def test_outline_match_ignores_size_and_place_but_not_shape():
    reference = picture((50, 100, 99, 299))
    assert llm_object.outline_match(reference, picture((10, 10, 34, 109))) == pytest.approx(1, abs=0.02)
    assert llm_object.outline_match(reference, picture((10, 10, 109, 209))) == pytest.approx(0.5, abs=0.02)
    assert llm_object.outline_match(reference, picture((10, 10, 34, 109), mode="RGB")) is None