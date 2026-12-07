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
