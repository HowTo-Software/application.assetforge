"""Adaptive parallelism on a GPU: memory admission lets jobs overlap, the governor keeps the level only while measured jobs/hour keep rising."""

from datetime import timedelta

from assetforge_api.db import utcnow
from assetforge_api.models import Job, JobAttempt, Worker, new_id
from assetforge_api.scheduler.engines import concurrency_profile, parallel_gate

API = "/api/v1"


def _worker(db, name="gpu"):
    w = Worker(id=new_id("wrk_"), name=name, kind="nvidia", token_hash=new_id("h"), address="", hostname="", version="t", state="enabled",
               capabilities={}, limits={}, telemetry={})
    db.add(w)
    db.commit()
    return w


def _attempt(db, worker, start, seconds, kind="experimental.reconstruct", outcome="succeeded"):
    job = Job(id=new_id("job_"), asset_id=new_id("ast_"), name="j", job_type=kind, params={}, quality_profile="stylized_standard", formats=["glb"], tags=[],
              category="prop", status="succeeded", priority=0, requirements={}, depends_on=[], has_deps=False, attempts=1, max_attempts=3, plan=[],
              stages={}, progress=1.0, created_by="t")
    db.add(job)
    db.flush()
    db.add(JobAttempt(job_id=job.id, attempt_no=1, worker_id=worker.id, started_at=start, finished_at=start + timedelta(seconds=seconds), outcome=outcome))
    db.commit()
    return job


def _fake_running(n):
    return [Job(id=f"job_run{i}", job_type="experimental.reconstruct") for i in range(n)]


def test_profile_measures_the_parallelism_each_run_really_had(app):
    now = utcnow()
    with app.state.db.session() as db:
        w = _worker(db)
        t = now - timedelta(hours=3)
        for i in range(5):  # five solo runs of 100 s
            _attempt(db, w, t + timedelta(minutes=10 * i), 100)
        t2 = now - timedelta(hours=1)
        for i in range(4):  # four pairs overlapping, 150 s each (2 jobs in 150 s = 48 jobs/h against 36 solo)
            _attempt(db, w, t2 + timedelta(minutes=10 * i), 150)
            _attempt(db, w, t2 + timedelta(minutes=10 * i, seconds=10), 150)
        prof = concurrency_profile(db, w.id, "experimental.reconstruct", now)
        assert prof[1]["n"] == 5 and round(prof[1]["jobs_per_hour"]) == 36
        assert prof[2]["n"] == 8 and round(prof[2]["jobs_per_hour"]) == 48


def test_governor_explores_then_stops_when_more_jobs_do_not_raise_throughput(app):
    now = utcnow()
    with app.state.db.session() as db:
        w = _worker(db)
        job = Job(job_type="experimental.reconstruct")
        assert parallel_gate(db, job, w, [], now, 4) is None  # idle GPU: always
        assert parallel_gate(db, job, w, _fake_running(1), now, 4) is None  # no data for 2 at once yet: explore
        assert "limite de 2" in parallel_gate(db, job, w, _fake_running(2), now, 2)
        t = now - timedelta(hours=5)
        for i in range(5):
            _attempt(db, w, t + timedelta(minutes=10 * i), 100)  # solo: 36 jobs/h
        t2 = now - timedelta(hours=2)
        for i in range(4):  # pairs that take twice as long each: no gain at all (36 jobs/h)
            _attempt(db, w, t2 + timedelta(minutes=10 * i), 200)
            _attempt(db, w, t2 + timedelta(minutes=10 * i, seconds=5), 200)
        why = parallel_gate(db, job, w, _fake_running(1), now, 4)
        assert why and "não aumentou a vazão" in why and "mantendo 1" in why
        assert parallel_gate(db, job, w, _fake_running(2), now, 4) is None  # level 3 was never tried: the governor only judges what it measured
        assert parallel_gate(db, Job(job_type="reference.generate"), w, _fake_running(1), now, 4) is None  # another job type has its own profile


def test_queue_state_reports_each_gpu_and_its_measured_levels(client, admin, make_worker):
    make_worker(kind="nvidia", features=("engine.trellis2-gguf",), name="gpu-x")
    gpus = client.get(f"{API}/queue/state", headers=admin).json()["gpus"]
    assert gpus == [{"worker": "gpu-x", "running": 0, "max_parallel": 4, "by_parallelism": {}}]


def test_a_level_that_crashes_jobs_is_not_a_fast_level(app):
    now = utcnow()
    with app.state.db.session() as db:
        w = _worker(db)
        job = Job(job_type="experimental.reconstruct")
        t = now - timedelta(hours=5)
        for i in range(5):
            _attempt(db, w, t + timedelta(minutes=10 * i), 100)  # solo: 36 jobs/h
        t2 = now - timedelta(hours=2)
        for i in range(4):  # pairs finish quickly when they work (60 jobs/h if all worked) but half of them crash
            _attempt(db, w, t2 + timedelta(minutes=10 * i), 120)
            _attempt(db, w, t2 + timedelta(minutes=10 * i, seconds=5), 120, outcome="failed")
        prof = concurrency_profile(db, w.id, "experimental.reconstruct", now)
        assert prof[2]["failed"] == 4 and prof[2]["n"] == 4 and round(prof[2]["jobs_per_hour"]) == 30  # 60/h x 50% success
        why = parallel_gate(db, job, w, _fake_running(1), now, 4)
        assert why and "4 falha(s)" in why
