"""The polygon-budget stage: a dense textured master becomes a light, recognisable, textured model."""

import numpy as np
import pytest
import trimesh
from PIL import Image

pytest.importorskip("fast_simplification")
pytest.importorskip("xatlas")
pytest.importorskip("scipy")

from assetforge_optimization import lowpoly  # noqa: E402
from assetforge_validation import validate_glb  # noqa: E402


def dense_master(subdivisions: int = 6):
    """A red sphere with a blue band, spherical UVs and a 256 px texture: ~82k triangles."""
    mesh = trimesh.creation.icosphere(subdivisions=subdivisions, radius=1.0)
    v = mesh.vertices
    u = (np.arctan2(v[:, 2], v[:, 0]) / (2 * np.pi)) % 1.0
    w = (v[:, 1] + 1) / 2
    texture = np.zeros((256, 256, 3), np.uint8)
    texture[:] = (220, 30, 30)
    texture[100:156] = (30, 30, 220)  # rows 100-155 of 256 = the band around v = 0.5
    mesh.visual = trimesh.visual.TextureVisuals(uv=np.stack([u, w], 1), material=trimesh.visual.material.PBRMaterial(baseColorTexture=Image.fromarray(texture)))
    return mesh


def test_reduces_to_the_budget_and_keeps_shape_and_colour(tmp_path):
    master = dense_master()
    assert len(master.faces) > 50_000
    result = lowpoly.build_low_poly(master, 2000, 512, True)
    report = result.report
    assert report["triangles"] <= 2000
    assert report["source_triangles"] == len(master.faces)
    assert report["deviation"]["p95_pct"] < 1.0  # stays within 1 % of the bounding-box diagonal
    albedo = np.asarray(result.mesh.visual.material.baseColorTexture)
    red, blue = (albedo[..., 0] > 150) & (albedo[..., 2] < 90), (albedo[..., 2] > 150) & (albedo[..., 0] < 90)
    assert red.sum() > 1000 and blue.sum() > 200  # both colours survived the bake
    path = tmp_path / "low.glb"
    trimesh.Scene(result.mesh).export(path, file_type="glb")
    checked = validate_glb(path, require_bottom_center=False)
    assert checked.passed and checked.metrics["glb_triangles"] <= 2000
    reloaded = trimesh.load_scene(path, process=False).to_geometry()
    assert reloaded.visual.kind == "texture" and reloaded.visual.material.normalTexture is not None


def test_budget_below_the_floor_is_refused():
    with pytest.raises(lowpoly.LowPolyError):
        lowpoly.build_low_poly(dense_master(3), 50)


def test_a_mesh_already_under_budget_is_only_retextured():
    master = dense_master(3)
    result = lowpoly.build_low_poly(master, 5000, 256, False)
    assert result.report["triangles"] == len(master.faces) and result.report["normal_map"] is False


def test_normal_map_uses_the_opengl_tangent_convention():
    # a flat quad whose UVs follow +x (u) and +y (v); the master surface is tilted towards +x for the first run, towards +y for the second
    vertices = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float64)
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    uvs = vertices[:, :2].copy()
    normals = np.tile([0.0, 0.0, 1.0], (4, 1))
    rng = np.random.default_rng(0)
    points = np.column_stack([rng.random(4000), rng.random(4000), np.zeros(4000)])
    for tilt, channel in (((0.5, 0.0, 0.866), 0), ((0.0, 0.5, 0.866), 1)):
        src_n = np.tile(np.array(tilt) / np.linalg.norm(tilt), (len(points), 1))
        colors = np.full((len(points), 3), 100.0, dtype=np.float32)
        _, normal_image, _ = lowpoly.bake((points, src_n, colors), vertices, faces, uvs, normals, 64, True)
        pixels = np.asarray(normal_image)[8:56, 8:56].reshape(-1, 3).mean(axis=0)
        assert pixels[channel] > 128 + 40, pixels  # red grows with +u, green with +v
        assert abs(pixels[1 - channel] - 128) < 12 and pixels[2] > 200


def test_uv_seams_do_not_stop_the_simplifier():
    """Engines duplicate vertices along UV seams. As a triangle soup (every corner its own vertex) the budget must still be reached."""
    sphere = trimesh.creation.icosphere(subdivisions=5)
    soup_vertices = sphere.vertices[sphere.faces].reshape(-1, 3)
    soup_faces = np.arange(len(soup_vertices)).reshape(-1, 3)
    vertices, faces = lowpoly.simplify(soup_vertices, soup_faces, 1500)
    assert 200 < len(faces) <= 1500
