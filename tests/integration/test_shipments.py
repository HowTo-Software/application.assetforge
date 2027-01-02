"""Chunked upload + archive import + queue of reconstruction jobs ("remessas")."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
import time
import zipfile
from io import BytesIO

import pytest
from assetforge_api.main import create_app
from fastapi.testclient import TestClient
from PIL import Image

from conftest import ADMIN_PW, make_settings

CHUNK = 64 * 1024


def png(color, size=(96, 64)):
    b = BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def noise_png():
    b = BytesIO()
    Image.frombytes("RGB", (64, 64), os.urandom(64 * 64 * 3)).save(b, "PNG")
    return b.getvalue()


def jpg(color):
    b = BytesIO()
    Image.new("RGB", (96, 64), color).save(b, "JPEG")
    return b.getvalue()


def make_zip(files: dict[str, bytes], store_big=0) -> bytes:
    b = BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        if store_big:
            zf.writestr(zipfile.ZipInfo("big/padding.bin"), os.urandom(store_big))  # incompressible: forces several chunks
    return b.getvalue()


def upload(client, admin, data: bytes, filename="remessa.zip", chunk=CHUNK, reverse=True) -> str:
    init = client.post("/api/v1/uploads", headers=admin, json={"filename": filename, "size": len(data), "chunk_size": chunk,
                                                              "sha256": hashlib.sha256(data).hexdigest()})
    assert init.status_code == 201, init.text
    info = init.json()
    size = info["chunk_size"]
    order = list(range(info["total_chunks"]))
    for i in (reversed(order) if reverse else order):
        part = data[i * size:(i + 1) * size]
        r = client.put(f"/api/v1/uploads/{info['id']}/chunks/{i}", headers={**admin, "X-Chunk-SHA256": hashlib.sha256(part).hexdigest()}, content=part)
        assert r.status_code == 200, r.text
    done = client.post(f"/api/v1/uploads/{info['id']}/complete", headers=admin)
    assert done.status_code == 200, done.text
    return info["id"]


def wait_status(client, admin, shipment_id, wanted=("ready", "failed", "queued"), timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/v1/shipments/{shipment_id}?limit=1000", headers=admin).json()
        if s["status"] in wanted:
            return s
        time.sleep(0.1)
    raise AssertionError(f"shipment stuck: {s}")


def create(client, admin, upload_id, **over):
    body = {"name": "Remessa de teste", "upload_id": upload_id, "analyze": False, "default_category": "prop"} | over
    r = client.post("/api/v1/shipments", headers=admin, json=body)
    assert r.status_code == 202, r.text
    return r.json()["id"]


def items_by_name(shipment):
    return {i["name"]: i for i in shipment["items"]}


@pytest.fixture
def make_client(tmp_path):
    made = []

    def factory(**settings):
        app = create_app(make_settings(tmp_path, **settings), start_reaper=False)
        c = TestClient(app)
        c.__enter__()
        made.append((c, app))
        r = c.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_PW})
        return c, {"Authorization": f"Bearer {r.json()['access_token']}"}, app

    yield factory
    for c, app in made:
        c.__exit__(None, None, None)
        app.state.db.dispose()


# ----------------------------------------------------------------------------- upload
def test_chunked_upload_out_of_order_with_resume_and_integrity(client, admin, app):
    data = os.urandom(CHUNK * 3 + 1234)
    init = client.post("/api/v1/uploads", headers=admin, json={"filename": "x.zip", "size": len(data), "chunk_size": CHUNK,
                                                              "sha256": hashlib.sha256(data).hexdigest()}).json()
    uid, n = init["id"], init["total_chunks"]
    assert n == 4
    put = lambda i, body, **h: client.put(f"/api/v1/uploads/{uid}/chunks/{i}", headers={**admin, **h}, content=body)  # noqa: E731
    assert put(3, data[3 * CHUNK:]).status_code == 200  # the short last chunk first
    assert put(1, data[CHUNK:2 * CHUNK]).status_code == 200
    assert put(0, b"x" * CHUNK, **{"X-Chunk-SHA256": "0" * 64}).status_code == 422  # wrong digest is refused and NOT recorded
    assert put(0, b"x" * 10).status_code == 422  # wrong length
    status = client.get(f"/api/v1/uploads/{uid}", headers=admin).json()
    assert status["received"] == [1, 3] and not status["complete_ready"]  # what a resuming client asks for
    missing = client.post(f"/api/v1/uploads/{uid}/complete", headers=admin)
    assert missing.status_code == 409 and missing.json()["detail"]["missing"] == [0, 2]
    assert put(0, data[:CHUNK]).status_code == 200
    assert put(0, data[:CHUNK]).status_code == 200  # a retry of a chunk is harmless
    assert put(2, data[2 * CHUNK:3 * CHUNK]).status_code == 200
    done = client.post(f"/api/v1/uploads/{uid}/complete", headers=admin)
    assert done.status_code == 200 and done.json()["sha256"] == hashlib.sha256(data).hexdigest()
    assert (app.state.storage.root / "uploads" / uid / "data").read_bytes() == data


def test_whole_file_digest_mismatch_and_size_limit(make_client):
    client, admin, _ = make_client(max_archive_gb=0.0002)  # ~215 KB
    too_big = client.post("/api/v1/uploads", headers=admin, json={"filename": "x.zip", "size": 300_000})
    assert too_big.status_code == 413
    data = os.urandom(CHUNK + 5)
    init = client.post("/api/v1/uploads", headers=admin, json={"filename": "x.zip", "size": len(data), "chunk_size": CHUNK, "sha256": "a" * 64}).json()
    for i in range(init["total_chunks"]):
        assert client.put(f"/api/v1/uploads/{init['id']}/chunks/{i}", headers=admin, content=data[i * CHUNK:(i + 1) * CHUNK]).status_code == 200
    bad = client.post(f"/api/v1/uploads/{init['id']}/complete", headers=admin)
    assert bad.status_code == 422 and "SHA-256" in bad.json()["detail"]


def test_uploads_require_login(client):
    assert client.post("/api/v1/uploads", json={"filename": "x.zip", "size": 10}).status_code == 401


# ----------------------------------------------------------------------------- archives -> items -> jobs
def archive_files():
    return {
        "van__front.jpg": jpg("red"), "van__back.png": png("darkred"),
        "props/crate.png": png("#6B4A32"), "props/barrel.png": png("gray"),
        "house/front.png": png("white"), "house/right.png": png("#E2D2B0"), "house/back.png": png("#EEE4CE"), "house/three_quarter.png": png("#CDB48C"),
        "solo.png": png("blue"), "solo_copy.png": png("blue"),
        "bad.png": b"this is not an image",
        "../evil.png": png("black"), "__MACOSX/._junk.png": png("black"), "readme.txt": b"hello",
        "manifest.csv": b"asset,category,engine,name\nhouse,building,pixal3d-mv,Casa Principal\n",
    }


def test_zip_remessa_groups_assets_and_creates_the_queue(client, admin, app):
    uid = upload(client, admin, make_zip(archive_files(), store_big=CHUNK * 2))
    sid = create(client, admin, uid)
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    assert shipment["status"] == "ready", shipment
    items = items_by_name(shipment)
    assert set(items) == {"van", "props - crate", "props - barrel", "Casa Principal", "solo", "solo_copy", "bad"}
    assert items["van"]["views"] == ["back", "front"] and items["Casa Principal"]["views"] == ["back", "front", "right", "three_quarter"]
    assert items["solo_copy"]["status"] == "duplicate" and "solo" in items["solo_copy"]["error"]
    assert items["bad"]["status"] == "rejected"
    assert any("evil" in n for n in shipment["progress"]["notes"]) or shipment["progress"]["rejected_members"] >= 1
    assert shipment["progress"]["ignored"] >= 2  # readme.txt + the macOS junk + padding handled as non-image
    assert items["Casa Principal"]["category"] == "building" and items["Casa Principal"]["effective_engine"] == "pixal3d-mv"  # from manifest.csv
    assert items["van"]["effective_engine"] == "trellis2-gguf"  # auto + default category "prop"

    # engine per category in bulk, then per item
    r = client.post(f"/api/v1/shipments/{sid}/items/assign", headers=admin, json={"where_category": "none", "set_category": "vehicle"})
    assert r.status_code == 200 and r.json()["changed"] == 4  # van, crate, barrel, solo (category was empty; "prop" is only the shipment default)
    shipment = client.get(f"/api/v1/shipments/{sid}?limit=1000", headers=admin).json()
    assert items_by_name(shipment)["van"]["effective_engine"] == "pixal3d-sv"  # auto -> vehicle -> pixal3d-sv
    crate = items_by_name(shipment)["props - crate"]
    r = client.patch(f"/api/v1/shipments/{sid}/items/{crate['id']}", headers=admin, json={"category": "prop", "engine": "trellis2-gguf"})
    assert r.status_code == 200 and r.json()["effective_engine"] == "trellis2-gguf"
    barrel = items_by_name(shipment)["props - barrel"]
    assert client.patch(f"/api/v1/shipments/{sid}/items/{barrel['id']}", headers=admin, json={"excluded": True}).json()["status"] == "excluded"

    assert shipment["options"]["polygon_budget"] == 10_000  # the default: a game-ready model, not the engine's millions of faces
    assert client.patch(f"/api/v1/shipments/{sid}", headers=admin, json={"polygon_budget": 100}).status_code == 422
    assert client.patch(f"/api/v1/shipments/{sid}", headers=admin, json={"polygon_budget": 3000}).json()["options"]["polygon_budget"] == 3000

    queued = client.post(f"/api/v1/shipments/{sid}/enqueue", headers=admin, json={"priority": 5})
    assert queued.status_code == 201, queued.text
    out = queued.json()
    assert out["jobs_created"] == 4 and out["not_queued_count"] == 0  # van, crate, Casa Principal, solo (barrel excluded, copy duplicate, bad rejected)
    jobs = client.get(f"/api/v1/jobs?batch_id={out['batch_id']}&limit=100", headers=admin).json()
    rows = {j["name"]: j for j in (jobs["items"] if isinstance(jobs, dict) else jobs)}
    assert set(rows) == {"van", "props - crate", "Casa Principal", "solo"}
    detail = {n: client.get(f"/api/v1/jobs/{j['id']}", headers=admin).json() for n, j in rows.items()}
    assert detail["Casa Principal"]["params"]["engine"] == "pixal3d-mv" and set(detail["Casa Principal"]["params"]["references"]) == {"front", "right", "back", "three_quarter"}
    assert detail["van"]["params"]["engine"] == "pixal3d-sv" and set(detail["van"]["params"]["references"]) == {"front"}
    assert detail["props - crate"]["params"]["engine"] == "trellis2-gguf" and detail["props - crate"]["params"]["category"] == "prop"
    assert all(d["priority"] == 5 for d in detail.values())
    assert all(d["params"]["polygon_budget"] == 3000 for d in detail.values())
    assert all("engine.polygon-budget" in d["requirements"]["features"] for d in detail.values())  # only workers with the light-model stage may take them

    again = client.post(f"/api/v1/shipments/{sid}/enqueue", headers=admin, json={}).json()
    assert again["jobs_created"] == 0  # idempotent: nothing is queued twice
    final = client.get(f"/api/v1/shipments/{sid}", headers=admin).json()
    assert final["status"] == "queued" and final["batch"]["total"] == 4


def test_archive_is_deleted_after_import_unless_kept(client, admin, app):
    files = {"x.png": png("red")}
    first = upload(client, admin, make_zip(files))
    shipment = wait_status(client, admin, create(client, admin, first), ("ready", "failed"))
    assert shipment["progress"]["archive_deleted"] is True
    assert not (app.state.storage.root / "uploads" / first).exists()
    kept = upload(client, admin, make_zip(files))
    wait_status(client, admin, create(client, admin, kept, keep_archive=True), ("ready", "failed"))
    assert (app.state.storage.root / "uploads" / kept / "data").is_file()
    assert client.post("/api/v1/shipments", headers=admin, json={"name": "again", "upload_id": first}).status_code == 409  # consumed uploads cannot be reused


def test_missing_views_or_category_are_reported_not_silently_queued(client, admin):
    files = {"carro/front.png": png("red"), "carro/right.png": png("blue"), "caixa.png": png("green")}
    sid = create(client, admin, upload(client, admin, make_zip(files)), default_category=None, engine="pixal3d-mv")
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    assert shipment["status"] == "ready"
    out = client.post(f"/api/v1/shipments/{sid}/enqueue", headers=admin, json={}).json()
    assert out["jobs_created"] == 0 and out["not_queued_count"] == 2
    reasons = " ".join(x["error"] for x in out["not_queued"])
    assert "vistas" in reasons  # a missing category never blocks the queue any more: it is derived (or generic); missing views still do


def test_tar_gz_archive_and_symlink_are_handled(client, admin):
    raw = BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tf:
        for name, data in {"a.png": png("red"), "b.png": png("green")}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, BytesIO(data))
        link = tarfile.TarInfo("link.png")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tf.addfile(link)
    sid = create(client, admin, upload(client, admin, raw.getvalue(), "lote.tar.gz"))
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    assert shipment["status"] == "ready" and shipment["progress"]["archive_kind"] == "tar"
    assert sorted(items_by_name(shipment)) == ["a", "b"]
    assert shipment["progress"]["rejected_members"] == 1


def test_archive_bomb_and_garbage_are_refused(make_client):
    client, admin, _ = make_client(import_max_files=3)
    many = {f"i{n}.png": png("red") for n in range(6)}
    sid = create(client, admin, upload(client, admin, make_zip(many)))
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    assert shipment["status"] == "failed" and "mais de 3" in shipment["error"]

    client2, admin2, _ = make_client(import_max_uncompressed_gb=0.000001)  # ~1 KB declared
    sid = create(client2, admin2, upload(client2, admin2, make_zip({"big.png": noise_png()})))
    assert "zip bomb" in wait_status(client2, admin2, sid, ("ready", "failed"))["error"]

    garbage = upload(client, admin, os.urandom(1000), "x.zip")
    assert "não reconhecido" in wait_status(client, admin, create(client, admin, garbage), ("ready", "failed"))["error"]


def test_shipment_is_resumed_after_a_restart(make_client, tmp_path):
    client, admin, app = make_client()
    uid = upload(client, admin, make_zip({"x.png": png("red"), "y.png": png("blue")}))
    from assetforge_api.models import Shipment

    with app.state.db.session() as db:  # simulate a crash: the shipment was left in "extracting" with nothing done
        s = Shipment(name="meio", upload_id=uid, status="extracting", created_by="admin", options={"analyze": False}, default_category="prop")
        db.add(s)
        db.commit()
        sid = s.id
    from assetforge_api.shipment_import import resume_interrupted

    assert resume_interrupted(app) == 1
    assert wait_status(client, admin, sid, ("ready", "failed"))["status"] == "ready"
    assert len(client.get(f"/api/v1/shipments/{sid}", headers=admin).json()["items"]) == 2


def test_local_vision_reading_sets_category_and_survives_an_outage(client, admin, app, monkeypatch):
    from assetforge_api.ai import gateway, vision as mod

    calls = []

    def fake(settings, png_bytes, size, attempts=2, model=None):
        calls.append(size)
        if len(calls) == 3:
            raise gateway.GatewayError("serviço de visão não está pronto")  # the GPU box went away mid-shipment
        tier = "vehicle" if len(calls) == 1 else "building"
        return {"valid": True, "open": True, "kind": tier, "tier": tier, "subject": "red car", "subject_pt": "carro vermelho", "description": "A red car.",
                "colors": ["red"], "isolated_object": True, "confidence": 0.9}

    monkeypatch.setattr(mod, "identify_with_retry", fake)
    app.state.settings.llm_gateway_url, app.state.settings.llm_gateway_key = "http://fake", "sk-fake"
    files = {"a.png": png("red"), "b.png": png("green"), "c.png": png("blue")}
    sid = create(client, admin, upload(client, admin, make_zip(files)), analyze=True, default_category=None)
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    assert shipment["status"] == "ready"  # an outage never blocks the shipment
    cats = {i["name"]: i["category"] for i in shipment["items"]}
    assert cats == {"a": "vehicle", "b": "building", "c": None}
    assert "interrompida" in shipment["progress"]["analysis"]


def test_open_identification_derives_tier_and_can_be_edited_and_reread(client, admin, app, monkeypatch):
    from assetforge_api.ai import gateway, vision as mod

    seen = []

    def fake(settings, png_bytes, size, attempts=2, model=None):
        seen.append(model)
        return {"valid": True, "open": True, "kind": "creature", "tier": "npc", "subject": "brown dog", "subject_pt": "cachorro marrom",
                "description": "A short-legged brown dog.", "colors": ["brown"], "materials": ["fur"], "parts": ["ears"], "isolated_object": True, "confidence": 0.8}

    monkeypatch.setattr(mod, "identify_with_retry", fake)
    app.state.settings.llm_gateway_url, app.state.settings.llm_gateway_key = "http://fake", "sk-fake"
    sid = create(client, admin, upload(client, admin, make_zip({"x.png": png("red")})), analyze=True, default_category=None, vision="vision")
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    item = shipment["items"][0]
    assert item["category"] == "npc" and item["analysis"]["subject_pt"] == "cachorro marrom" and seen == ["vision"]
    # the person corrects the subject: the tier follows, the description is kept, and a re-read does not overwrite the correction
    edited = client.patch(f"/api/v1/shipments/{sid}/items/{item['id']}", headers=admin, json={"subject": "red motorcycle"}).json()
    assert edited["category"] == "vehicle" and edited["analysis"]["edited"] is True
    assert client.post(f"/api/v1/shipments/{sid}/reanalyze", headers=admin, json={"vision": "vision"}).status_code == 202
    after = wait_status(client, admin, sid, ("ready", "failed"))["items"][0]
    assert after["analysis"]["subject"] == "red motorcycle"
    # nothing to choose: an item with no category still queues (generic prop) when the engine only needs the front view
    out = client.post(f"/api/v1/shipments/{sid}/enqueue", headers=admin, json={}).json()
    assert out["jobs_created"] == 1


def test_identify_parser_and_tier_rules():
    from assetforge_vision.identify import kind_from_words, parse_identification, tier_of

    ident = parse_identification('{"subject":"WW2 fighter plane","kind":"aircraft","description":"d","colors":["gray"],"isolated_object":true,"confidence":2}')
    assert ident.tier == "vehicle" and ident.confidence == 1.0
    assert tier_of("other", "a black cat") == "npc" and tier_of("weapon", "revolver") == "prop" and tier_of("", "casa azul") == "building"
    assert kind_from_words("uma moto vermelha") == "vehicle" and kind_from_words("espada") == "prop"
    assert parse_identification({"subject": "x", "kind": "not-a-kind"}).kind == "prop"


def test_contract_infers_the_tier_from_text_and_agrees_with_the_vision_package():
    from assetforge_contract.engines import ReconstructionParams, infer_tier
    from assetforge_vision.identify import kind_from_words, tier_of

    cases = {"um cachorro marrom": "npc", "a red sports car": "vehicle", "moto vermelha": "vehicle", "WW2 fighter plane": "vehicle",
             "casa azul de dois andares": "building", "revolver": "prop", "": "prop", "scatter": "prop"}  # "scatter" must not match "cat"
    for text, tier in cases.items():
        assert infer_tier(text) == tier, text
        assert tier_of(kind_from_words(text), text) == tier, text
    params = ReconstructionParams(engine="trellis2-gguf", references={}, prompt="um gato preto")
    assert params.category == "npc"
    assert ReconstructionParams(engine="trellis2-gguf", references={"front": "ref_000000000000"}).category == "prop"


def test_the_ai_agent_builds_a_shipment_on_cpu_workers(client, admin, make_worker):
    sid = create(client, admin, upload(client, admin, make_zip({"solo.png": archive_files()["solo.png"]})), engine="blender-agent", polygon_budget=0)
    wait_status(client, admin, sid, ("ready", "failed"))
    worker = make_worker(features=("blender", "agent.object", "agent.object-cut"))
    agent = next(e for e in client.get("/api/v1/shipments/engines", headers=admin).json()["items"] if e["id"] == "blender-agent")
    assert agent["workers"] == 1
    assert client.post(f"/api/v1/shipments/{sid}/enqueue", headers=admin, json={}).json()["jobs_created"] == 1
    job = worker.lease()["job"]
    assert job["job_type"] == "agent.object" and job["params"]["polygon_budget"] == 2_000_000 and len(job["params"]["reference_ids"]) == 1
