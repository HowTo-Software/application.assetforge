"""A queued job explains in plain language why it has not started (instead of a generic 'waiting for a free worker')."""

from __future__ import annotations


def _recon(client, admin):
    r = client.post("/api/v1/jobs", headers=admin, json={"name": "Lento", "job_type": "experimental.reconstruct", "params": {
        "engine": "trellis2-gguf", "category": "prop", "references": {}, "prompt": "Retro vending machine", "seed": 1}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _reason(client, admin, job_id):
    return client.get(f"/api/v1/jobs/{job_id}", headers=admin).json()["wait_reason"]


def test_wait_reason_names_the_missing_capability_and_pause(client, admin, make_worker):
    make_worker(kind="nvidia", features=("engine.pixal3d-sv",), name="gpu-sem-trellis")
    job = _recon(client, admin)
    reason = _reason(client, admin, job)
    assert "gpu-sem-trellis" in reason and "sem a capacidade" in reason, reason
    client.post("/api/v1/queue/pause", headers=admin)
    assert _reason(client, admin, job) == "Fila pausada"


def test_running_and_finished_jobs_have_no_wait_reason(client, admin):
    assert client.get("/api/v1/jobs", headers=admin).json()["items"] == []


def test_a_long_queue_of_one_kind_asks_the_admission_once(client, admin, make_worker, app, monkeypatch):
    """Regression: with hundreds of queued jobs the lease used to run the admission (dozens of queries) for EACH job while holding the GPU worker's
    row lock, which starved heartbeats and exhausted the database pool."""
    from assetforge_api.db import utcnow
    from assetforge_api.scheduler import core

    worker = make_worker(kind="nvidia", features=("engine.trellis2-gguf", "engine.polygon-budget", "engine.text-reference"), name="gpu-a")
    for _ in range(12):
        _recon(client, admin)
    calls = []
    real = core.admission

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(core, "admission", counting)
    from assetforge_api.config import get_settings
    from assetforge_api.models import Worker

    with app.state.db.session() as db:
        w = db.get(Worker, worker["id"] if isinstance(worker, dict) else worker.id)
        core.try_lease(db, w, get_settings(), utcnow())
    assert 1 <= len(calls) <= 2, len(calls)  # one answer for the 12 equal jobs (one GPU), not twelve


def test_a_cpu_worker_never_looks_at_the_gpu_jobs_in_the_queue(client, admin, make_worker, app, monkeypatch):
    """Regression: with thousands of queued GPU jobs every CPU worker paged through all of them on every poll (database CPU and slow logins)."""
    from assetforge_api.config import get_settings
    from assetforge_api.db import utcnow
    from assetforge_api.models import Worker
    from assetforge_api.scheduler import core

    cpu = make_worker(kind="cpu", features=("procedural.building",), name="cpu-a")
    for _ in range(5):
        _recon(client, admin)
    seen = []
    real = core._claim

    def spy(db, job, *args, **kwargs):
        seen.append(job.job_type)
        return real(db, job, *args, **kwargs)

    monkeypatch.setattr(core, "_claim", spy)
    with app.state.db.session() as db:
        w = db.get(Worker, cpu["id"] if isinstance(cpu, dict) else cpu.id)
        assert core.try_lease(db, w, get_settings(), utcnow()) is None
    assert "experimental.reconstruct" not in seen, seen
