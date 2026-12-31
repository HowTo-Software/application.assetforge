"""Function check, request ids and verbose logging, against the real app."""

import logging
import threading

import pytest
from assetforge_api import diagnostics, shipment_import
from assetforge_api.ai import vision
from assetforge_api.models import Event, Job
from assetforge_contract import logs
from sqlalchemy import select

API = "/api/v1"


def _run(client, admin, **body) -> dict:
    r = client.post(f"{API}/diagnostics/checks", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return {c["id"]: c for c in r.json()["checks"]}


def test_every_function_gets_a_named_result_and_leaves_nothing_behind(client, admin, app, make_worker):
    make_worker().heartbeat()
    before = {p.name for p in app.state.storage.root.iterdir()}
    checks = _run(client, admin)
    assert list(checks) == [c.id for c in diagnostics.CHECKS]
    broken = {k: c for k, c in checks.items() if c["status"] == "fail"}
    assert not broken, broken
    for used in ("server.login", "database.read", "database.write", "database.schema", "storage.write", "generator.planner", "generator.geometry",
                 "import.pool", "workers.online"):
        assert checks[used]["status"] == "pass", checks[used]
    assert checks["gateway.connection"]["status"] == "skip"  # off is not broken
    assert {p.name for p in app.state.storage.root.iterdir()} == before
    with app.state.db.session() as db:
        assert db.scalar(select(Event.id).where(Event.type == "diagnostics.probe")) is None


def test_problems_are_named(client, admin, app, make_worker, job_body):
    assert _run(client, admin)["workers.online"]["status"] == "warn"  # nobody to do the work
    worker = make_worker(features=("something.else",))
    worker.heartbeat()
    client.post(f"{API}/jobs", headers=admin, json=job_body())
    app.state.settings.llm_gateway_url, app.state.settings.llm_gateway_key = "http://127.0.0.1:9", "sk-nobody-listens"
    app.state.settings.dashboard_dir = app.state.storage.root / "nowhere"
    checks = _run(client, admin)
    assert checks["queue.placement"]["status"] == "warn" and checks["queue.placement"]["values"] == ["procedural.building"]
    assert checks["gateway.connection"]["status"] == "fail" and "inacess" in checks["gateway.connection"]["detail"]
    assert checks["server.dashboard"]["status"] == "fail"


def test_a_job_for_another_machine_or_worker_is_not_placeable(client, admin, app, make_worker, job_body):
    worker = make_worker()
    worker.heartbeat()
    job_id = client.post(f"{API}/jobs", headers=admin, json=job_body()).json()["id"]

    def placement(machines, pinned):
        with app.state.db.session() as db:
            job = db.get(Job, job_id)
            job.requirements, job.pinned_worker_id = {**job.requirements, "machines": machines}, pinned
            db.commit()
        return _run(client, admin)["queue.placement"]["status"]

    assert placement([], None) == "pass" and placement([], worker.id) == "pass"
    assert placement(["spark"], None) == "warn" and placement([], "wrk_elsewhere") == "warn"


def test_background_work_keeps_the_id_of_its_request(app, monkeypatch):
    seen: dict[str, str] = {}
    done = threading.Event()
    monkeypatch.setattr(shipment_import, "run_pipeline", lambda *_: seen.update(imports=logs.request_id.get()))
    monkeypatch.setattr(vision.VisionJobs, "_run", staticmethod(lambda *_: (seen.update(vision=logs.request_id.get()), done.set())))
    token = logs.request_id.set("req-background")
    try:
        shipment_import.start(app, "shp_x")
        vision.VisionJobs().submit(app.state.settings, b"", (1, 1))
    finally:
        logs.request_id.reset(token)
    app.state.import_pool.submit(lambda: None).result(5)
    assert done.wait(5) and seen == {"imports": "req-background", "vision": "req-background"}


def test_a_check_that_crashes_is_a_failure_of_that_function_only(client, admin, app, monkeypatch):
    monkeypatch.setattr(app.state.storage, "free_bytes", lambda: 1 / 0)
    checks = _run(client, admin)
    assert checks["storage.space"]["status"] == "fail" and "ZeroDivisionError" in checks["storage.space"]["detail"]
    assert checks["generator.geometry"]["status"] == "pass"


def test_a_job_left_without_its_worker_is_found(client, admin, app, make_worker, job_body):
    worker = make_worker()
    client.post(f"{API}/jobs", headers=admin, json=job_body())
    lease = worker.lease()
    assert _run(client, admin)["queue.leases"]["status"] == "pass"
    with app.state.db.session() as db:
        job = db.get(Job, lease["job_id"])
        job.lease_expires_at = job.created_at.replace(year=job.created_at.year - 1)
        db.commit()
    assert _run(client, admin)["queue.leases"]["values"] == [lease["job_id"]]


def test_diagnostics_are_for_administrators(client, admin):
    client.post(f"{API}/auth/users", headers=admin, json={"username": "oper", "password": "operator-pass-1", "role": "operator"})
    token = client.post(f"{API}/auth/login", json={"username": "oper", "password": "operator-pass-1"}).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.post(f"{API}/diagnostics/checks", headers=h, json={}).status_code == 403
    assert client.get(f"{API}/diagnostics/logs", headers=h).status_code == 403
    assert client.put(f"{API}/diagnostics/logs/verbose", headers=h, json={"minutes": 5}).status_code == 403


def test_every_answer_has_a_request_id_and_an_error_can_be_found_by_it(client, admin, app):
    assert client.get(f"{API}/health", headers={"X-Request-ID": "from-the-client-1"}).headers["x-request-id"] == "from-the-client-1"
    forged = client.get(f"{API}/health", headers={"X-Request-ID": "bad id\twith spaces"}).headers["x-request-id"]
    assert " " not in forged and len(forged) == 16

    @app.get("/boom")
    def boom():
        raise RuntimeError("password=hunter2 leaked")

    app.router.routes.insert(0, app.router.routes.pop())
    r = client.get("/boom?token=secret-token")
    assert r.status_code == 500 and r.json()["request_id"] == r.headers["x-request-id"] and "hunter2" not in r.text
    lines = client.get(f"{API}/diagnostics/logs", headers=admin, params={"q": r.json()["request_id"]}).json()["items"]
    assert any("RuntimeError" in line.get("exc", "") for line in lines)
    assert "hunter2" not in str(lines) and "secret-token" not in str(lines)


def test_verbose_logging_shows_every_request_and_can_be_switched_off(client, admin):
    def paths(level):
        items = client.get(f"{API}/diagnostics/logs", headers=admin, params={"level": level, "q": "/jobs"}).json()["items"]
        return [i for i in items if i["msg"] == "request"]

    client.get(f"{API}/jobs", headers=admin)
    assert not paths("DEBUG")
    on = client.put(f"{API}/diagnostics/logs/verbose", headers=admin, json={"minutes": 5}).json()
    assert on["level"] == "DEBUG" and on["verbose_until"]
    client.get(f"{API}/jobs", headers=admin)
    assert len(paths("DEBUG")) == 1 and not paths("INFO")
    off = client.put(f"{API}/diagnostics/logs/verbose", headers=admin, json={"minutes": 0}).json()
    assert off == {"level": "INFO", "configured": "INFO", "verbose_until": None}
    assert logging.getLogger("assetforge").level == logging.INFO


@pytest.mark.parametrize("minutes", [-1, 241])
def test_verbose_time_is_bounded(client, admin, minutes):
    assert client.put(f"{API}/diagnostics/logs/verbose", headers=admin, json={"minutes": minutes}).status_code == 422

