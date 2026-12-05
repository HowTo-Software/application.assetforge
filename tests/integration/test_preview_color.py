"""The thumbnail of a reconstructed model must show its colour (it used to be flat grey, sampled from a few thousand triangles)."""

import numpy as np
import trimesh
from assetforge_worker.engine_job import preview
from PIL import Image


def test_preview_uses_vertex_colours(tmp_path):
    mesh = trimesh.creation.icosphere(subdivisions=4, radius=0.5)
    mesh.visual = trimesh.visual.ColorVisuals(mesh, vertex_colors=np.tile([200, 30, 30, 255], (len(mesh.vertices), 1)))
    out = tmp_path / "t.png"
    preview(trimesh.Scene(mesh), out)
    pixels = np.asarray(Image.open(out).convert("RGB")).astype(int)
    object_pixels = pixels[(np.abs(pixels - np.array([232, 236, 239])).sum(axis=2) > 40)]
    assert len(object_pixels) > 5000
    assert object_pixels[:, 0].mean() > object_pixels[:, 1].mean() + 40  # clearly red, not grey


def test_preview_without_colour_is_grey_but_does_not_fail(tmp_path):
    out = tmp_path / "g.png"
    preview(trimesh.Scene(trimesh.creation.box()), out)
    assert out.is_file()


def test_preview_of_a_textured_light_mesh_reads_the_texture(tmp_path):
    mesh = trimesh.creation.box(extents=(1, 1, 1))
    uv = np.array([[v[0] + 0.5, v[1] + 0.5] for v in mesh.vertices])
    texture = Image.new("RGB", (8, 8), (20, 40, 220))  # blue texture
    mesh.visual = trimesh.visual.TextureVisuals(uv=uv, image=texture)
    out = tmp_path / "tex.png"
    preview(trimesh.Scene(mesh), out)
    pixels = np.asarray(Image.open(out).convert("RGB")).astype(int)
    body = pixels[(np.abs(pixels - np.array([232, 236, 239])).sum(axis=2) > 40)]
    assert len(body) > 5000 and body[:, 2].mean() > body[:, 0].mean() + 40
