"""Hank Assets items: server-side pages, search and bulk actions (read with the AI, exclude/include, delete)."""

from __future__ import annotations

import time

from test_shipments import create, make_zip, png, upload, wait_status

API = "/api/v1"
COLORS = ["red", "green", "blue", "yellow", "white", "black", "gray"]


def _shipment(client, admin, **over):
    files = {f"item{n}.png": png(c) for n, c in enumerate(COLORS)}
    sid = create(client, admin, upload(client, admin, make_zip(files)), **over)
    wait_status(client, admin, sid, ("ready",))
    return sid


def test_items_come_in_pages_with_the_total_and_a_search(client, admin):
    sid = _shipment(client, admin)
    page = client.get(f"{API}/shipments/{sid}", headers=admin, params={"status": "ready", "limit": 5, "offset": 0}).json()
    assert len(page["items"]) == 5 and page["items_total"] == 7
    rest = client.get(f"{API}/shipments/{sid}", headers=admin, params={"status": "ready", "limit": 5, "offset": 5}).json()
    assert [i["name"] for i in rest["items"]] == ["item5", "item6"]
    found = client.get(f"{API}/shipments/{sid}", headers=admin, params={"q": "item3"}).json()
    assert found["items_total"] == 1 and found["items"][0]["name"] == "item3"


def test_bulk_exclude_include_and_delete(app, client, admin):
    sid = _shipment(client, admin)
    items = {i["name"]: i for i in client.get(f"{API}/shipments/{sid}", headers=admin).json()["items"]}
    pick = [items["item0"]["id"], items["item1"]["id"]]
    assert client.post(f"{API}/shipments/{sid}/items/bulk", headers=admin, json={"action": "exclude", "ids": pick}).json()["changed"] == 2
    counts = client.get(f"{API}/shipments/{sid}", headers=admin).json()["item_counts"]
    assert counts == {"ready": 5, "excluded": 2}
    assert client.post(f"{API}/shipments/{sid}/items/bulk", headers=admin, json={"action": "include", "all": True, "status": "excluded"}).json()["changed"] == 2
    refs = app.state.storage.root / "references"
    before = len(list(refs.glob("ref_*.png")))
    out = client.post(f"{API}/shipments/{sid}/items/bulk", headers=admin, json={"action": "delete", "all": True, "q": "item6"}).json()
    assert out["changed"] == 1 and len(list(refs.glob("ref_*.png"))) == before - 1
    assert client.get(f"{API}/shipments/{sid}", headers=admin).json()["items_total"] == 6
    assert client.post(f"{API}/shipments/{sid}/items/bulk", headers=admin, json={"action": "delete"}).status_code == 422


def test_bulk_read_with_the_ai_fills_what_it_is_and_never_auto_queues(app, client, admin, monkeypatch):
    from assetforge_api.routers import shipments as mod

    seen = []

    def fake(settings, png_bytes, size, attempts=2, model=None):
        seen.append(model)
        return {"valid": True, "open": True, "kind": "prop", "tier": "prop", "subject": "red box", "subject_pt": "caixa vermelha",
                "description": "A red box.", "colors": ["red"], "isolated_object": True, "confidence": 0.9}

    monkeypatch.setattr(mod, "analyze_png", fake)
    sid = _shipment(client, admin)  # analyze=False in the helper: nothing was read yet
    from assetforge_api.models import Shipment

    with app.state.db.session() as db:  # the shipment asks to queue everything after reading; a re-read must still not queue
        sh = db.get(Shipment, sid)
        sh.options = {**sh.options, "auto_enqueue": True}
        db.commit()
    app.state.settings.llm_gateway_url, app.state.settings.llm_gateway_key = "http://fake", "sk-fake"
    ids = [i["id"] for i in client.get(f"{API}/shipments/{sid}", headers=admin, params={"limit": 3}).json()["items"]]
    r = client.post(f"{API}/shipments/{sid}/items/bulk", headers=admin, json={"action": "reanalyze", "ids": ids, "vision": "vision"})
    assert r.json()["changed"] == 3
    s = wait_status(client, admin, sid, ("ready",))
    read = [i for i in s["items"] if i["analysis"]]
    assert len(read) == 3 and all(i["analysis"]["description"] == "A red box." for i in read) and seen == ["vision"] * 3
    assert s["status"] == "ready" and not s.get("batch_id")  # auto-enqueue stays for the import; a re-read never queues 3D jobs
    time.sleep(0.2)
    assert client.get(f"{API}/jobs", headers=admin).json()["total"] == 0
