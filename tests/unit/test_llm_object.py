"""Prompts and measurements of ``agent.object``."""

from __future__ import annotations

import io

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


def test_outline_match_ignores_size_and_place_but_not_shape():
    reference = picture((50, 100, 99, 299))
    assert llm_object.outline_match(reference, picture((10, 10, 34, 109))) == pytest.approx(1, abs=0.02)
    assert llm_object.outline_match(reference, picture((10, 10, 109, 209))) == pytest.approx(0.5, abs=0.02)
    assert llm_object.outline_match(reference, picture((10, 10, 34, 109), mode="RGB")) is None