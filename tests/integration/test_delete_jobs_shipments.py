"""Deleting finished jobs and shipments, and a cancel that the worker never acknowledges."""

from __future__ import annotations

from datetime import timedelta

from assetforge_api.db import utcnow
from assetforge_api.scheduler import core

from test_shipments import create, make_zip, png, upload, wait_status

API = "/api/v1"


def _job(client, admin, body):
    r = client.post(f"{API}/jobs", headers=admin, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_finished_jobs_can_be_deleted_one_by_one_or_by_status(client, admin, job_body, make_worker):
    a, b, c = (_job(client, admin, job_body(f"j{i}")) for i in range(3))
    assert client.delete(f"{API}/jobs/{a['id']}", headers=admin).status_code == 409  # still queued: cancel first
    for j in (a, b):
        client.post(f"{API}/jobs/{j['id']}/cancel", headers=admin)
    assert client.delete(f"{API}/jobs/{a['id']}", headers=admin).json() == {"deleted": 1}
    assert client.get(f"{API}/jobs/{a['id']}", headers=admin).status_code == 404
    out = client.post(f"{API}/jobs/delete", headers=admin, json={"statuses": ["failed", "cancelled"]}).json()
    assert out == {"deleted": 1}  # b; c is queued and is never touched
    assert client.get(f"{API}/jobs/{c['id']}", headers=admin).json()["status"] == "queued"
    assert client.post(f"{API}/jobs/delete", headers=admin, json={}).status_code == 422


def test_a_cancel_the_worker_never_acknowledges_is_forced_after_the_grace_time(app, client, admin, make_worker, job_body):
    w = make_worker()
    j = _job(client, admin, job_body())
    lease = w.lease()
    client.post(f"{API}/jobs/{j['id']}/cancel", headers=admin)
    settings = app.state.settings
    with app.state.db.session() as db:
        assert core.reap(db, settings, now=utcnow())["cancel_forced"] == 0  # the worker still has time to stop
        assert core.reap(db, settings, now=utcnow() + timedelta(seconds=settings.cancel_grace_seconds + 5))["cancel_forced"] == 1
    got = client.get(f"{API}/jobs/{j['id']}", headers=admin).json()
    assert got["status"] == "cancelled" and "did not stop" in got["error"]
    assert w.events(lease, []).status_code == 409  # the late worker has no lease any more
    assert client.delete(f"{API}/jobs/{j['id']}", headers=admin).json() == {"deleted": 1}


def test_shipments_can_be_deleted_but_not_while_their_jobs_run(app, client, admin):
    sid = create(client, admin, upload(client, admin, make_zip({"a.png": png("red"), "b.png": png("blue")})))
    s = wait_status(client, admin, sid, ("ready",))
    refs = app.state.storage.root / "references"
    assert len(list(refs.glob("ref_*.png"))) == 2
    out = client.post(f"{API}/shipments/{sid}/enqueue", headers=admin, json={}).json()
    assert out["jobs_created"] == 2
    assert client.delete(f"{API}/shipments/{sid}", headers=admin).status_code == 409  # 3D jobs still queued
    client.post(f"{API}/shipments/{sid}/cancel", headers=admin)
    assert client.delete(f"{API}/shipments/{sid}", headers=admin).json() == {"deleted": sid, "items": 2}
    assert client.get(f"{API}/shipments/{sid}", headers=admin).status_code == 404
    assert len(list(refs.glob("ref_*.png"))) == 2  # the cancelled jobs still point at their pictures (Retry works)
    assert not (app.state.storage.root / "uploads" / s["upload_id"]).exists()

    other = create(client, admin, upload(client, admin, make_zip({"c.png": png("green")})))
    wait_status(client, admin, other, ("ready",))
    assert client.delete(f"{API}/shipments/{other}", headers=admin).status_code == 200
    assert len(list(refs.glob("ref_*.png"))) == 2  # never queued: its picture went with it
