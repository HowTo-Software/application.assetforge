"""Import from a read-only source folder (a NAS share in production): images -> Hank Assets items, meshes -> Library."""

from __future__ import annotations

import time

import pytest
import trimesh
from assetforge_api import folder_import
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


def test_a_nas_that_is_not_mounted_is_unavailable_and_never_imported(c, source):
    source.rename(source.with_name("elsewhere"))
    source.mkdir()  # what is left of a mount point
    assert c.get(f"{API}/shipments/sources").json() == [{"name": "clone-z", "available": False}]
    for r in (c.get(f"{API}/shipments/sources/clone-z"), c.post(f"{API}/shipments/from-folder", json={"source": "clone-z"})):
        assert r.status_code == 404 and "not mounted" in r.json()["detail"]


def test_files_left_under_the_mount_point_of_a_nas_are_never_imported(c, source, monkeypatch):
    monkeypatch.setattr(folder_import, "NAS_ROOT", source.parent)
    assert c.get(f"{API}/shipments/sources").json() == [{"name": "clone-z", "available": False}]  # has files, but nothing is mounted
    assert c.post(f"{API}/shipments/from-folder", json={"source": "clone-z"}).status_code == 404
    monkeypatch.setattr("os.path.ismount", lambda path: path == source)
    assert c.get(f"{API}/shipments/sources").json() == [{"name": "clone-z", "available": True}]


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


def _import_worker(c, features=("import.mesh",)):
    enr = c.post(f"{API}/workers/enrollment-tokens", json={"label": "importer"}).json()["token"]
    r = c.post(f"{API}/worker/register", json={"enrollment_token": enr, "name": "importer", "kind": "cpu",
                                              "capabilities": {"features": list(features)}, "limits": {"max_concurrent_jobs": 1, "cpu_cores": 4, "ram_mb": 8192}})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _run_worker_jobs(c, wh, tmp_path) -> dict[str, str]:
    """Lease every queued job like the real agent: download the input, run the worker's import code, upload, complete/fail."""
    import hashlib

    from assetforge_export.mesh_import import run_import_job

    outcome = {}
    while (r := c.post(f"{API}/worker/lease", headers=wh)).status_code == 200:
        lease = r.json()
        jid, tok = lease["job_id"], lease["lease_token"]
        work = tmp_path / jid
        work.mkdir()
        inp = c.get(f"{API}/worker/jobs/{jid}/input", headers={**wh, "X-Lease-Token": tok})
        assert inp.status_code == 200, inp.text
        (work / "input.tar").write_bytes(inp.content)
        try:
            result = run_import_job(lease["job"], work, lambda ev: None)
        except ValueError as exc:
            c.post(f"{API}/worker/jobs/{jid}/fail", headers=wh, json={"lease_token": tok, "error": str(exc), "retryable": False})
            outcome[lease["job"]["name"]] = "failed"
            continue
        for f in result["files"]:
            data = (work / "out" / f["name"]).read_bytes()
            up = c.put(f"{API}/worker/jobs/{jid}/artifacts/{f['name']}", content=data,
                       headers={**wh, "X-Lease-Token": tok, "X-SHA256": hashlib.sha256(data).hexdigest()})
            assert up.status_code == 201, up.text
        done = c.post(f"{API}/worker/jobs/{jid}/complete", headers=wh, json={"lease_token": tok, "result": result})
        assert done.status_code == 200, done.text
        outcome[lease["job"]["name"]] = "succeeded"
    return outcome


def test_with_an_import_worker_online_the_meshes_are_converted_by_the_workers(c, source, tmp_path):
    wh = _import_worker(c)
    s = _wait(c, c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes", "images": False, "analyze": False}).json()["id"])
    p = s["progress"]
    assert (p["meshes_total"], p["meshes_queued"], p["meshes_created"]) == (4, 4, 0) and p["import_batch"]
    assert not c.get(f"{API}/assets", params={"tag": "imported"}).json()["items"]  # nothing was converted in the API process

    assert _run_worker_jobs(c, wh, tmp_path) == {"Acorn": "succeeded", "Bolt": "succeeded", "Broken": "failed", "Lamp": "succeeded"}
    lib = {a["name"]: a for a in c.get(f"{API}/assets", params={"tag": "imported"}).json()["items"]}
    assert set(lib) == {"Acorn", "Bolt", "Lamp"} and lib["Acorn"]["triangle_count"] == 12
    acorn = c.get(f"{API}/assets/{lib['Acorn']['id']}").json()
    assert acorn["has_thumbnail"] and acorn["manifest"]["source"]["path"] == "assets/item-meshes/Acorn/Acorn.obj"
    thumb = Image.open(BytesIO(c.get(f"{API}/assets/{lib['Acorn']['id']}/files/thumbnail.png").content)).convert("RGB")
    assert thumb.getpixel((5, 5)) == (255, 0, 0)  # the item's own picture (Acorn.png, red), as with a local import

    # a re-import sees the worker-made versions: nothing is queued again
    s2 = _wait(c, c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes", "images": False, "analyze": False}).json()["id"])
    assert (s2["progress"]["meshes_unchanged"], s2["progress"]["meshes_queued"]) == (3, 1)  # only Broken, which never made a version


def test_fbx_stays_in_the_api_when_no_worker_has_assimp(c, source, tmp_path):
    _import_worker(c)  # import.mesh only: no import.mesh-fbx
    crate = source / "assets/item-meshes/Crate"
    crate.mkdir()
    (crate / "crate.fbx").write_bytes(b"; FBX 7.4.0 project file\n")
    s = _wait(c, c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes/Crate", "images": False, "analyze": False}).json()["id"])
    assert s["progress"]["meshes_queued"] == 0 and s["progress"]["meshes_failed"] == 1  # tried locally (and this fake FBX cannot convert)

def test_a_top_level_mesh_gets_the_textures_of_its_sub_folders_but_not_other_items(tmp_path):
    from assetforge_api import folder_import

    root = tmp_path / "src"
    (root / "Crate" / "textures").mkdir(parents=True)
    (root / "Crate" / "crate.obj").write_text("v 0 0 0\n")
    (root / "Crate" / "crate.mtl").write_text("map_Kd textures/crate_albedo.png\n")
    _png("red", root / "Crate" / "textures" / "crate_albedo.png")
    (root / "Crate" / "Other").mkdir()
    (root / "Crate" / "Other" / "other.obj").write_text("v 0 0 0\n")
    _png("blue", root / "Crate" / "Other" / "other.png")
    settings = make_settings(tmp_path, import_sources=f"s={root}")
    _, members = folder_import.job_input_files(settings, {"source": "s", "base_rel": "Crate", "member": "crate.obj", "recursive": False})
    names = {m for m, _ in members}
    assert {"mesh/crate.obj", "mesh/crate.mtl", "mesh/textures/crate_albedo.png"} <= names
    assert not any("other" in m for m in names)  # a sub-folder with its own mesh is another item
    with pytest.raises(folder_import.SourceError):
        folder_import.job_input_files(settings, {"source": "s", "base_rel": "Crate", "member": "../../etc/passwd", "recursive": False})


def test_cancelling_the_shipment_cancels_its_queued_mesh_jobs(c, source):
    _import_worker(c)
    sid = c.post(f"{API}/shipments/from-folder", json={"source": "clone-z", "path": "assets/item-meshes", "images": False, "analyze": False}).json()["id"]
    s = _wait(c, sid)
    assert s["progress"]["meshes_queued"] == 4
    assert c.post(f"{API}/shipments/{sid}/cancel").json()["jobs_cancelled"] == 4
    jobs = c.get(f"{API}/jobs", params={"limit": 50}).json()
    jobs = jobs["items"] if isinstance(jobs, dict) else jobs
    assert {j["status"] for j in jobs if j["job_type"] == "import.mesh"} == {"cancelled"}