"""Import from a read-only source folder (a NAS share in production): images -> Hank Assets items, meshes -> Library."""

from __future__ import annotations

import time

import pytest
import trimesh
from assetforge_api.main import create_app
from fastapi.testclient import TestClient
from io import BytesIO

from PIL import Image

from conftest import ADMIN_PW, make_settings

API = "/api/v1"


def _png(color, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (96, 64), color).save(path, "PNG")


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "clone-z"
    items = root / "assets" / "item-meshes"
    _png("red", items / "Acorn" / "Acorn.png")
    _png("blue", items / "Acorn" / "render-2.png")
    trimesh.creation.box((0.2, 0.3, 0.2)).export(items / "Acorn" / "Acorn.obj")
    _png("green", items / "Bolt" / "bolt_front.png")
    (items / "Bolt" / "Bolt.glb").write_bytes(trimesh.creation.icosphere().export(file_type="glb"))
    (items / "Broken").mkdir()
    (items / "Broken" / "Broken.glb").write_bytes(b"not a glb")
    _png("white", items / "OnlyPicture" / "OnlyPicture.png")
    # nested like a real asset folder: the render stands for the item, texture maps never do, one mesh in two formats -> the GLB only
    _png("gray", items / "Lamp" / "textures" / "Lamp_basecolor.png")
    _png("gray", items / "Lamp" / "Lamp_normal.png")
    _png("yellow", items / "Lamp" / "renders" / "Lamp_preview.png")
    (items / "Lamp" / "model").mkdir()
    trimesh.creation.cylinder(0.1, 0.5).export(items / "Lamp" / "model" / "Lamp.obj")
    (items / "Lamp" / "model" / "Lamp.glb").write_bytes(trimesh.creation.cylinder(0.1, 0.5).export(file_type="glb"))
    _png("black", items / "TexturesOnly" / "textures" / "x_roughness.png")
    return root


@pytest.fixture
def c(tmp_path, source):
    app = create_app(make_settings(tmp_path, import_sources=f"clone-z={source}", import_min_free_gb=0.001,
                                   import_max_uncompressed_gb=0.000001), start_reaper=False)  # archive limits never apply to a source folder
    with TestClient(app) as client:
        token = client.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PW}).json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


def _wait(c, sid):
    for _ in range(300):
        s = c.get(f"{API}/shipments/{sid}?limit=1000").json()
        if s["status"] in ("ready", "failed"):
            return s
        time.sleep(0.05)
    raise AssertionError(s)


def _snapshot(root):
    return sorted((str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*"))


def test_sources_are_listed_and_browsed_without_leaving_them(c):
    assert c.get(f"{API}/shipments/sources").json() == [{"name": "clone-z", "available": True}]
    b = c.get(f"{API}/shipments/sources/clone-z", params={"path": "assets/item-meshes"}).json()
    counts = {f["name"]: (f["images"], f["meshes"]) for f in b["folders"]}
    assert b["folders_total"] == 6 and counts["Acorn"] == (2, 1) and counts["Lamp"] == (1, 2)  # any depth, texture maps not counted
    for bad in ("../", "assets/../../", "/etc"):
        assert c.get(f"{API}/shipments/sources/clone-z", params={"path": bad}).status_code == 404
    assert c.get(f"{API}/shipments/sources/nope").status_code == 404


def test_folder_import_puts_images_in_hank_and_meshes_in_the_library(c, source):
    before = _snapshot(source)
    r = c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes", "analyze": False})
    assert r.status_code == 202, r.text
    s = _wait(c, r.json()["id"])
    assert s["status"] == "ready" and s["name"] == "item-meshes"
    ready = {i["name"]: i for i in s["items"] if i["status"] == "ready"}
    # every picture is its own asset (named after its folder when it is alone there); texture maps never become one
    assert sorted(ready) == ["Acorn - Acorn", "Acorn - render-2", "Bolt", "Lamp", "OnlyPicture"]
    p = s["progress"]
    assert (p["meshes_total"], p["meshes_created"], p["meshes_failed"]) == (4, 3, 1) and any("Broken" in n for n in p["notes"])
    lib = {a["name"]: a for a in c.get(f"{API}/assets", params={"tag": "imported"}).json()["items"]}
    assert set(lib) == {"Acorn", "Bolt", "Lamp"} and lib["Acorn"]["triangle_count"] == 12  # the OBJ box, converted to GLB
    lamp = c.get(f"{API}/assets/{lib['Lamp']['id']}").json()
    assert lamp["manifest"]["source"]["path"].endswith("Lamp/model/Lamp.glb")  # of the two formats, the GLB
    front = c.get(f"{API}/references/{ready['Lamp']['front_reference']}")
    assert Image.open(BytesIO(front.content)).getpixel((5, 5))[:3] == (255, 255, 0)  # the yellow render, not a texture map
    detail = c.get(f"{API}/assets/{lib['Acorn']['id']}").json()
    files = {f["name"] for f in detail["files"]}
    assert detail["has_thumbnail"] and detail["validation_passed"] and detail["manifest"]["source"]["path"] == "assets/item-meshes/Acorn/Acorn.obj"
    assert {"model.glb", "thumbnail.png", "manifest.json", "validation.json"} <= files
    assert c.get(f"{API}/assets/{lib['Bolt']['id']}/files/model.glb").status_code == 200
    assert _snapshot(source) == before  # the source is only read

    # a re-import keeps the Library as it is; a changed mesh becomes a new version of the same asset
    s2 = _wait(c, c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes", "analyze": False}).json()["id"])
    assert (s2["progress"]["meshes_unchanged"], s2["progress"]["meshes_created"]) == (3, 0)
    (source / "assets/item-meshes/Bolt/Bolt.glb").write_bytes(trimesh.creation.box().export(file_type="glb"))
    s3 = _wait(c, c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes", "images": False, "analyze": False}).json()["id"])
    assert s3["progress"]["meshes_updated"] == 1 and not s3["items"]
    assert c.get(f"{API}/assets/{lib['Bolt']['id']}").json()["current_version"] == 2


def test_folder_import_refuses_unknown_sources_and_escapes(c):
    assert c.post(f"{API}/shipments/from-folder", json={"source": "nope"}).status_code == 404
    assert c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "../.."}).status_code == 404
    assert c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "images": False, "meshes": False}).status_code == 422


def test_without_sources_folder_import_is_off(tmp_path):
    app = create_app(make_settings(tmp_path), start_reaper=False)
    with TestClient(app) as client:
        token = client.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PW}).json()["access_token"]
        assert client.get(f"{API}/shipments/sources", headers={"Authorization": f"Bearer {token}"}).json() == []


@pytest.mark.skipif(__import__("shutil").which("assimp") is None, reason="assimp-utils is not installed here (it is in the central image)")
def test_a_real_fbx_becomes_a_library_glb(c, source):
    import subprocess

    obj = source / "assets/item-meshes/Crate/crate.obj"
    obj.parent.mkdir()
    trimesh.creation.box((1, 2, 3)).export(obj)
    subprocess.run(["assimp", "export", str(obj), str(obj.with_suffix(".fbx")), "-ffbx"], check=True, capture_output=True)
    obj.unlink()
    s = _wait(c, c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes/Crate", "images": False}).json()["id"])
    assert s["progress"]["meshes_created"] == 1, s["progress"]
    crate = next(a for a in c.get(f"{API}/assets", params={"tag": "imported"}).json()["items"] if a["name"] == "Crate")
    files = {f["name"] for f in c.get(f"{API}/assets/{crate['id']}").json()["files"]}
    assert crate["triangle_count"] == 12 and {"model.glb", "source.fbx"} <= files  # the original FBX stays downloadable


def test_fbx_is_converted_with_assimp_when_available(tmp_path):
    from assetforge_api import folder_import

    fbx = tmp_path / "x.fbx"
    fbx.write_bytes(b"; FBX 7.4.0 project file\n")
    out = tmp_path / "x.glb"
    if folder_import.shutil.which("assimp") is None:
        with pytest.raises(ValueError, match="assimp"):
            folder_import.to_glb(fbx, out)
    else:
        with pytest.raises(ValueError, match="could not convert"):
            folder_import.to_glb(fbx, out)  # an invalid FBX is a readable error, never a crash


def test_big_folders_are_listed_without_walking_every_sub_folder(tmp_path, source):
    from assetforge_api import folder_import

    settings = make_settings(tmp_path, import_sources=f"clone-z={source}")
    b = folder_import.browse(settings, "clone-z", "assets/item-meshes", count_limit=2)
    assert b["folders_total"] == 6 and all(f["images"] is None and f["meshes"] is None for f in b["folders"])
