"""Scheduler: capability/resource matching, leasing, retries and abandoned-job recovery.

Design (see docs/ARCHITECTURE.md, ADR-002): the queue lives in the relational database and workers PULL
jobs through a lease. This gives capability-aware routing (a Celery/Redis queue cannot route on live
VRAM/limits), crash recovery for free (all state is durable) and one fewer service to operate.

Safety properties:
* A job is claimed with a conditional ``UPDATE ... WHERE status='queued'`` -> exactly one worker wins.
* Every lease has an opaque token; progress/upload/complete calls must present it (stale or duplicate
  workers get 409 and cannot corrupt state).
* Leases expire unless the worker heartbeats; expired jobs are marked ``abandoned`` and re-queued
  (bounded by ``max_attempts``) with exponential backoff.
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import String, and_, case, cast, func, or_, select, update
from sqlalchemy.orm import Session, aliased
from assetforge_contract.engines import RECONSTRUCT, TEXT_REFERENCE

from ..config import Settings
from ..db import chunked, utcnow
from ..models import Asset, AssetVersion, Job, JobAttempt, JobLog, Worker, new_id
from ..services import emit_event, get_setting
from .engines import admission, estimate, estimate_reference

TERMINAL = ("succeeded", "failed", "cancelled")
ADAPTIVE_JOBS = {RECONSTRUCT, TEXT_REFERENCE}
LEASE_PAGE = 2000  # queued rows (light shape columns, not whole jobs) read per query while looking for one this worker can take
LOAD_CHUNK = 50  # jobs loaded together from such a page when they still need the per-job checks


# ------------------------------------------------------------------------------ requirements
def requirements_for(job_type: str, formats: list[str], vram_mb: int = 7000, provider: str | None = None, cpu3d_cores: int = 12,
                     cpu3d_ram_mb: int = 16384, params: dict | None = None) -> dict:
    if job_type == RECONSTRUCT:
        features = [f"engine.{params['engine']}", "engine.polygon-budget"]  # the worker understands polygon_budget and the light-model stage
        if params.get("prompt"):
            features.append("engine.text-reference")
        return {"features": features, **estimate(params, unified=False)}
    if job_type == TEXT_REFERENCE:
        return {"features": ["engine.split-reference"], **estimate_reference(unified=False)}
    if job_type == "asset.prepare":
        features = ["asset.prepare", "blender"]
        if params and params.get("method", "legacy") != "legacy":
            features.append("asset.prepare-optimization")
            if params.get("evaluation_profile") == "city-screen-v1":
                features.append("asset.prepare-screen-v1")
            elif params.get("evaluation_profile") == "city-category-v1":
                features.append("asset.prepare-category-v1")
            if params["method"] == "instant":
                features.append("asset.prepare-instant")
        elif params and params["lod_ratios"][0] < 1:
            features.append("asset.prepare-density")
        return {"features": features, "cpu_cores": 4, "ram_mb": 4096, "vram_mb": 0}
    if job_type == "ai.image_to_3d" and provider in ("sf3d", "triposr"):
        # CPU-only providers: no VRAM; reserve cores/RAM of the node. Needs Blender (post-processing) and that provider's container.
        return {"features": ["ai.image_to_3d", f"provider.{provider}", "blender"], "cpu_cores": cpu3d_cores, "ram_mb": cpu3d_ram_mb, "vram_mb": 0}
    if job_type == "agent.building":
        # cloud AI is reached through the API; the worker only needs Blender (build + review renders) and some CPU
        return {"features": ["agent.building", "blender"], "cpu_cores": 4, "ram_mb": 4096, "vram_mb": 0}
    if job_type == "agent.object":  # most of its time is spent waiting for the AI
        return {"features": ["agent.object", "agent.object-cut", "blender"], "cpu_cores": 4, "ram_mb": 5120, "vram_mb": 0}  # 4 GB in the sandbox (sandbox.MAX_MEMORY)
    if job_type.startswith("ai."):
        # generative jobs need a ComfyUI/Intel-GPU node, Blender for post-processing, and reserve VRAM
        return {"features": [job_type, "comfyui", "blender"], "cpu_cores": 2, "ram_mb": 8192, "vram_mb": vram_mb}
    features = [job_type]
    cpu_cores = 1
    if "blend" in formats or "fbx" in formats:
        features.append("blender")
    if "blender" in features:
        cpu_cores = 2
    return {"features": features, "cpu_cores": cpu_cores, "ram_mb": 1536, "vram_mb": 0}


def worker_online(worker: Worker, settings: Settings, now: datetime | None = None) -> bool:
    now = now or utcnow()
    return bool(worker.last_heartbeat and (now - worker.last_heartbeat).total_seconds() <= settings.worker_offline_seconds)


@dataclass
class Reserved:
    jobs: int = 0
    cpu_cores: float = 0
    ram_mb: float = 0
    vram_mb: float = 0


def reserved_for(db: Session, worker_id: str) -> Reserved:
    r = Reserved()
    for job in db.scalars(select(Job).where(Job.worker_id == worker_id, Job.status == "running")):
        req = job.requirements or {}
        r.jobs += 1
        r.cpu_cores += req.get("cpu_cores", 1)
        r.ram_mb += req.get("ram_mb", 0)
        r.vram_mb += req.get("vram_mb", 0)
    return r


MACHINES = ("4090", "spark")


def machine_of(worker: Worker) -> str | None:
    """Which GPU machine a worker runs on: ``spark`` (unified-memory GB10) or ``4090``; None when it cannot be told. Telemetry first, then the name."""
    gpu = (worker.telemetry or {}).get("engine_gpu") or {}
    gpu_name = str(gpu.get("name") or "").lower()
    if gpu.get("unified") is True or "gb10" in gpu_name:
        return "spark"
    if "4090" in gpu_name:
        return "4090"
    label = f"{worker.name} {worker.hostname}".lower()
    if "spark" in label:
        return "spark"
    if "4090" in label:
        return "4090"
    return None


def incompatibility(job: Job, worker: Worker, res: Reserved) -> str | None:
    """Return why ``worker`` cannot take ``job`` right now, or None if it can."""
    req, caps, lim = job.requirements or {}, worker.capabilities or {}, worker.limits or {}
    missing = [f for f in req.get("features", []) if f not in set(caps.get("features", []))]
    if missing:
        return f"missing capabilities: {', '.join(missing)}"
    machines = req.get("machines")
    if machines and machine_of(worker) not in machines:
        return f"machine {machine_of(worker) or 'unknown'} not selected for this job"
    if job.job_type in ADAPTIVE_JOBS:
        return None
    kinds = req.get("worker_kinds")
    if kinds and worker.kind not in kinds:
        return f"worker kind {worker.kind} not allowed"
    if res.jobs >= lim.get("max_concurrent_jobs", 1):
        return "worker at max_concurrent_jobs"
    if lim.get("cpu_cores") is not None and res.cpu_cores + req.get("cpu_cores", 1) > lim["cpu_cores"]:
        return "cpu reservation exceeded"
    if lim.get("ram_mb") is not None and res.ram_mb + req.get("ram_mb", 0) > lim["ram_mb"]:
        return "ram reservation exceeded"
    if req.get("vram_mb", 0) > 0:
        free = (lim.get("vram_mb") or 0) - res.vram_mb
        if req["vram_mb"] > free:
            return "vram reservation exceeded"
    return None


def dependencies_state(db: Session, job: Job) -> str:
    """ready | waiting | failed"""
    if not job.depends_on:
        return "ready"
    rows = [r for ids in chunked(job.depends_on) for r in db.execute(select(Job.id, Job.status).where(Job.id.in_(ids)))]
    found = {r[0]: r[1] for r in rows}
    if any(found.get(d) in ("failed", "cancelled") for d in job.depends_on) or any(d not in found for d in job.depends_on):
        return "failed"
    return "ready" if all(found[d] == "succeeded" for d in job.depends_on) else "waiting"


def next_version(db: Session, asset_id: str) -> int:
    cur = db.scalar(select(AssetVersion.version).where(AssetVersion.asset_id == asset_id)
                    .order_by(AssetVersion.version.desc()).limit(1))
    return (cur or 0) + 1


def server_log(db: Session, job: Job, message: str, level: str = "info") -> None:
    db.add(JobLog(job_id=job.id, attempt_no=job.attempts, level=level, source="server", message=message))


def admission_key(job: Job) -> str:
    """Everything the admission decision reads from a job: two jobs with the same key get the same answer in the same instant."""
    p = job.params or {}
    return json.dumps([job.job_type, job.category, job.pinned_worker_id, job.requirements or {}, p.get("engine"), p.get("resolution"),
                       bool(p.get("prompt")), bool(p.get("skip_decimation")), p.get("max_tokens"), p.get("texture_size")],
                      sort_keys=True, default=str)


def rank_workers(db: Session, job: Job, workers: list[Worker], settings: Settings, now: datetime,
                 running_by_worker: dict[str, list[Job]]) -> list[tuple[float, Worker, dict]]:
    """Rank workers that can accept the exact job now, using the same admission as leasing."""
    choices = []
    for candidate in workers:
        if (candidate.kind != "nvidia" or candidate.state != "enabled" or not worker_online(candidate, settings, now)
                or (job.pinned_worker_id and job.pinned_worker_id != candidate.id)
                or incompatibility(job, candidate, Reserved()) is not None):
            continue
        running = running_by_worker.get(candidate.id, [])
        need, _ = admission(db, job, candidate, running, now, settings.gpu_max_parallel)
        if need is None:
            continue
        utilization = (candidate.telemetry or {}).get("engine_gpu", {}).get("utilization_percent") or 0
        score = need.get("historical_seconds", need["expected_seconds"]) * (1 + utilization / 200 + len(running) / 5)
        choices.append((score, candidate, need))
    return sorted(choices, key=lambda row: (row[0], row[1].id))


def running_by_nvidia_worker(db: Session, workers: list[Worker]) -> dict[str, list[Job]]:
    grouped: dict[str, list[Job]] = {}
    for running in db.scalars(select(Job).where(Job.status == "running", Job.worker_id.in_([w.id for w in workers]))):
        grouped.setdefault(running.worker_id, []).append(running)
    return grouped


_REASON_CACHE: dict = {}
REASON_TTL_SECONDS = 3.0


def wait_reason(db: Session, job: Job, settings: Settings, now: datetime | None = None) -> str:
    """Plain-language reason a queued job has not started yet (diagnosis only; leasing stays in try_lease)."""
    now = now or utcnow()
    if get_setting(db, "queue_paused", False):
        return "Fila pausada"
    if job.not_before and job.not_before > now:
        return "Agendado para mais tarde"
    state = dependencies_state(db, job)
    if state == "waiting":
        return "Aguardando o job anterior terminar"
    if state == "failed":
        return "Um job anterior falhou ou foi cancelado"
    if db.scalar(select(Job.id).where(Job.asset_id == job.asset_id, Job.status == "running", Job.id != job.id).limit(1)):
        return "Outro job do mesmo ativo está em execução"
    workers = list(db.scalars(select(Worker).order_by(Worker.name)))
    running = running_by_nvidia_worker(db, [w for w in workers if w.kind == "nvidia"])
    # The answer below only depends on the job's kind and on the fleet state: a page of 50 queued jobs asks the database once, not 50 times.
    cache_key = (admission_key(job), tuple((w.id, w.state, w.last_heartbeat, tuple(sorted(j.id for j in running.get(w.id, [])))) for w in workers))
    hit = _REASON_CACHE.get(cache_key)
    if hit and time.monotonic() - hit[0] < REASON_TTL_SECONDS:
        return hit[1]
    text = _worker_reasons(db, job, settings, now, workers, running)
    if len(_REASON_CACHE) > 256:
        _REASON_CACHE.clear()
    _REASON_CACHE[cache_key] = (time.monotonic(), text)
    return text


def _worker_reasons(db: Session, job: Job, settings: Settings, now: datetime, workers: list[Worker], running: dict[str, list[Job]]) -> str:
    reasons = []
    for w in workers:
        if job.pinned_worker_id and job.pinned_worker_id != w.id:
            continue
        if job.job_type in ADAPTIVE_JOBS and w.kind != "nvidia":
            continue
        if w.state != "enabled":
            reasons.append(f"{w.name}: desativado")
        elif not worker_online(w, settings, now):
            reasons.append(f"{w.name}: offline")
        elif (why := incompatibility(job, w, reserved_for(db, w.id))) is not None:
            if why.startswith("missing capabilities") and "engine.polygon-budget" in why:
                reasons.append(f"{w.name}: worker desatualizado (sem a etapa low-poly); precisa ser atualizado")
            elif why.startswith("missing capabilities"):
                reasons.append(f"{w.name}: sem a capacidade {why.split(': ', 1)[1]}")
            elif why == "worker at max_concurrent_jobs":
                reasons.append(f"{w.name}: ocupado com outro job")
            else:
                reasons.append(f"{w.name}: {why}")
        elif job.job_type in ADAPTIVE_JOBS:
            need, why = admission(db, job, w, running.get(w.id, []), now, settings.gpu_max_parallel)
            if need is None:
                reasons.append(f"{w.name}: {why}")
            else:
                return "Pronto: aguardando o próximo ciclo do agendador"
        else:
            return "Aguardando um worker livre"
    if job.pinned_worker_id and not reasons:
        return "O worker fixado para este job não está registrado"
    return " · ".join(reasons) or "Nenhum worker compatível registrado"


# ------------------------------------------------------------------------------ leasing
def try_lease(db: Session, worker: Worker, settings: Settings, now: datetime | None = None) -> Job | None:
    now = now or utcnow()
    adaptive = worker.kind == "nvidia"
    if adaptive:
        worker = db.scalar(select(Worker).where(Worker.id == worker.id).with_for_update()
                           .execution_options(populate_existing=True))
    if worker.state != "enabled" or get_setting(db, "queue_paused", False):
        return None
    res = reserved_for(db, worker.id)
    if not adaptive and res.jobs >= (worker.limits or {}).get("max_concurrent_jobs", 1):
        return None
    workers = []
    running = {}
    if adaptive:
        workers = list(db.scalars(select(Worker).where(Worker.kind == "nvidia", Worker.state == "enabled",
                                                      Worker.last_heartbeat >= now - timedelta(seconds=settings.worker_offline_seconds))))
        running = running_by_nvidia_worker(db, workers)
    # Jobs pinned to another worker or whose asset already has a running job can never be leased now: drop them in SQL, then page
    # through the rest so a long run of jobs this worker cannot take (e.g. hundreds of Blender jobs ahead of a plain-CPU worker)
    # no longer hides the compatible ones behind a fixed window.
    other = aliased(Job)
    busy_assets = select(other.asset_id).join(Asset, Asset.id == other.asset_id).where(other.status == "running")
    queue = (select(Job.id, Job.priority, Job.created_at, *_shape_columns())
             .where(Job.status == "queued", or_(Job.not_before.is_(None), Job.not_before <= now),
                    or_(Job.pinned_worker_id.is_(None), Job.pinned_worker_id == worker.id),
                    Job.asset_id.not_in(busy_assets))
             .order_by(Job.priority.desc(), Job.created_at.asc(), Job.id.asc()))
    if not adaptive:  # GPU engine jobs are only ever leased by NVIDIA workers: a CPU worker must not page through thousands of them on every poll
        queue = queue.where(Job.job_type.not_in(ADAPTIVE_JOBS))
    ranked_by_kind: dict[str, list] = {}  # jobs of one kind share one admission answer: ask the database once per kind, not once per queued job
    refused: set[tuple] = set()  # shapes this worker cannot take in this call: the rest of a big batch is skipped without loading each job
    last = None
    while True:
        page_query = queue
        if last is not None:  # keyset paging: each page is an index range after the previous one, not an ever-deeper OFFSET (quadratic on a big backlog)
            page_query = queue.where(or_(Job.priority < last.priority,
                                         and_(Job.priority == last.priority,
                                              or_(Job.created_at > last.created_at,
                                                  and_(Job.created_at == last.created_at, Job.id > last.id)))))
        page = db.execute(page_query.limit(LEASE_PAGE)).all()
        i = 0
        while i < len(page):
            chunk = []  # load the jobs still worth checking a few at a time: shapes refused meanwhile are never loaded at all
            while i < len(page) and len(chunk) < LOAD_CHUNK:
                if tuple(page[i][3:]) not in refused:
                    chunk.append(page[i])
                i += 1
            if not chunk:
                continue
            loaded = {j.id: j for j in db.scalars(select(Job).where(Job.id.in_([r.id for r in chunk])))}
            for row in chunk:
                shape = tuple(row[3:])
                job = loaded.get(row.id)
                if shape in refused or job is None or job.status != "queued":
                    continue
                if (leased := _claim(db, job, worker, res, settings, now, adaptive, workers, running, ranked_by_kind)) is not None:
                    return leased
                if _refused_by_shape(job, worker, res, adaptive, ranked_by_kind):
                    refused.add(shape)
        if len(page) < LEASE_PAGE:
            return None
        last = page[-1]


def _shape_columns() -> list:
    """SQL columns covering every job field that ``incompatibility`` and the GPU ranking (``admission_key``) read, at least as finely.
    Admission only asks whether there is a prompt; the contract makes it a non-empty string or absent, so presence is exactly that."""
    p = Job.params
    has_prompt = case((func.coalesce(p["prompt"].as_string(), "") == "", "0"), else_="1")
    return [Job.job_type, Job.category, Job.pinned_worker_id, cast(Job.requirements, String), p["engine"].as_string(), p["category"].as_string(),
            p["resolution"].as_string(), has_prompt, p["skip_decimation"].as_string(), p["max_tokens"].as_string(),
            p["texture_size"].as_string()]


def _refused_by_shape(job: Job, worker: Worker, res: Reserved, adaptive: bool, ranked_by_kind: dict[str, list]) -> bool:
    """True when ``_claim`` refused ``job`` for a reason every job of the same shape shares in this call (never for dependencies or asset locks)."""
    if incompatibility(job, worker, res) is not None:
        return True
    if job.job_type not in ADAPTIVE_JOBS:
        return False
    if not adaptive:
        return True
    ranked = ranked_by_kind.get(admission_key(job))
    return ranked is not None and (not ranked or ranked[0][1].id != worker.id)


def _claim(db: Session, job: Job, worker: Worker, res: Reserved, settings: Settings, now: datetime, adaptive: bool,
           workers: list[Worker], running: dict[str, list[Job]], ranked_by_kind: dict[str, list]) -> Job | None:
    if incompatibility(job, worker, res) is not None:
        return None
    if dependencies_state(db, job) != "ready":
        return None
    requirements = job.requirements
    if job.job_type in ADAPTIVE_JOBS:
        if not adaptive:
            return None
        key = admission_key(job)
        if key not in ranked_by_kind:
            ranked_by_kind[key] = rank_workers(db, job, workers, settings, now, running)
        ranked = ranked_by_kind[key]
        if not ranked or ranked[0][1].id != worker.id:
            return None
        requirements = dict(ranked[0][2])
    asset_query = select(Asset.id).where(Asset.id == job.asset_id)
    if db.scalar(asset_query):
        if not db.scalar(asset_query.with_for_update(skip_locked=True)):
            return None
        if db.scalar(select(Job.id).where(Job.asset_id == job.asset_id, Job.status == "running").limit(1)):
            return None
    token = secrets.token_hex(24)
    claimed = db.execute(
        update(Job).where(Job.id == job.id, Job.status == "queued").values(
            status="running", worker_id=worker.id, lease_token=token, requirements=requirements,
            lease_expires_at=now + timedelta(seconds=settings.lease_seconds), attempts=Job.attempts + 1,
            started_at=now, finished_at=None, progress=0.0, stages={}, plan=[], current_stage=None,
            cancel_requested=False, error=None, asset_version=next_version(db, job.asset_id),
        )
    )
    if claimed.rowcount != 1:  # lost the race to another worker
        return None
    db.refresh(job)
    db.add(JobAttempt(job_id=job.id, attempt_no=job.attempts, worker_id=worker.id, started_at=now))
    server_log(db, job, f"leased to worker {worker.name} (attempt {job.attempts}/{job.max_attempts})")
    emit_event(db, "job.started", job.id, worker_id=worker.id, attempt=job.attempts)
    return job


# ------------------------------------------------------------------------------ completion paths
def _close_attempt(db: Session, job: Job, outcome: str, error: str | None, now: datetime) -> None:
    row = db.scalar(select(JobAttempt).where(JobAttempt.job_id == job.id, JobAttempt.attempt_no == job.attempts))
    if row is not None and row.outcome == "running":
        row.outcome, row.error, row.finished_at = outcome, error, now


def fail_or_retry(db: Session, job: Job, settings: Settings, *, error: str, retryable: bool, outcome: str = "failed",
                  now: datetime | None = None, quota_wait_s: float | None = None) -> str:
    """Close the current attempt, then re-queue (with backoff) or mark the job terminal. Returns new status."""
    now = now or utcnow()
    worker = db.get(Worker, job.worker_id) if job.worker_id else None
    _close_attempt(db, job, outcome, error, now)
    if worker is not None and outcome == "failed":
        worker.jobs_failed += 1
    job.lease_token, job.lease_expires_at = None, None
    if job.cancel_requested:
        job.status, job.finished_at, job.error = "cancelled", now, "cancelled by request"
        server_log(db, job, "job cancelled")
        emit_event(db, "job.cancelled", job.id)
    elif quota_wait_s is not None and job.max_attempts < 60:
        # waiting for the AI quota to renew is not a failure of the job: re-queue it and give the attempt back (bounded)
        job.status, job.not_before, job.worker_id = "queued", now + timedelta(seconds=max(quota_wait_s, 30.0)), None
        job.max_attempts += 1
        job.error = error
        server_log(db, job, f"AI quota exhausted; resuming automatically in {int(max(quota_wait_s, 30.0))}s: {error[:300]}", "warning")
        emit_event(db, "job.requeued", job.id, reason="ai_quota")
    elif retryable and job.attempts < job.max_attempts:
        delay = settings.retry_backoff_seconds * (2 ** (job.attempts - 1))
        job.status, job.not_before, job.worker_id = "queued", now + timedelta(seconds=delay), None
        job.error = error
        server_log(db, job, f"attempt {job.attempts} {outcome}: {error}. Retrying in {delay}s", "warning")
        emit_event(db, "job.requeued", job.id, reason=outcome)
    else:
        job.status, job.finished_at, job.error = "failed", now, error
        server_log(db, job, f"job failed after {job.attempts} attempt(s): {error}", "error")
        emit_event(db, "job.failed", job.id, error=error[:300])
    return job.status


def mark_cancelled_ack(db: Session, job: Job, now: datetime | None = None) -> None:
    now = now or utcnow()
    _close_attempt(db, job, "cancelled", "cancelled by request", now)
    job.status, job.finished_at, job.lease_token, job.lease_expires_at = "cancelled", now, None, None
    job.error = "cancelled by request"
    server_log(db, job, "worker acknowledged cancellation")
    emit_event(db, "job.cancelled", job.id)


def mark_succeeded(db: Session, job: Job, now: datetime | None = None) -> None:
    now = now or utcnow()
    worker = db.get(Worker, job.worker_id) if job.worker_id else None
    _close_attempt(db, job, "succeeded", None, now)
    if worker is not None:
        worker.jobs_succeeded += 1
    job.status, job.finished_at, job.progress, job.error = "succeeded", now, 1.0, None
    # lease_token is kept so a retried "complete" call from the same worker stays idempotent
    job.lease_expires_at, job.current_stage = None, None
    emit_event(db, "job.succeeded", job.id, asset_id=job.asset_id)


def cancel_job(db: Session, job: Job, now: datetime | None = None) -> str:
    """Cooperative cancellation. Queued jobs stop immediately; running jobs are asked to stop."""
    now = now or utcnow()
    if job.status == "queued":
        job.status, job.finished_at, job.cancel_requested, job.error = "cancelled", now, True, "cancelled before start"
        server_log(db, job, "job cancelled before start")
        emit_event(db, "job.cancelled", job.id)
    elif job.status == "running":
        job.cancel_requested = True
        server_log(db, job, "cancellation requested; waiting for the worker to stop", "warning")
        emit_event(db, "job.cancelling", job.id)
    return job.status


# ------------------------------------------------------------------------------ reaper
def reap(db: Session, settings: Settings, now: datetime | None = None, *, allow_abandon: bool = True) -> dict[str, int]:
    """Recover expired leases and propagate dependency failures. Safe to call from many processes."""
    now = now or utcnow()
    stats = {"abandoned": 0, "dependency_failed": 0, "cancel_forced": 0}
    grace = now - timedelta(seconds=settings.cancel_grace_seconds)
    for job in db.scalars(select(Job).where(Job.status == "running", Job.cancel_requested.is_(True))).all():
        asked = db.scalar(select(JobLog.ts).where(JobLog.job_id == job.id, JobLog.source == "server",
                                                  JobLog.message.like("cancellation requested%")).order_by(JobLog.ts.desc()).limit(1))
        if asked is not None and asked.replace(tzinfo=asked.tzinfo or now.tzinfo) < grace:
            # the worker did not stop in time (e.g. stuck inside a long engine step): the server closes the job; when the worker
            # comes back, its heartbeat lists the job as lost and it stops, and its late result is refused (no lease any more)
            _close_attempt(db, job, "cancelled", "cancel forced by the server", now)
            job.status, job.finished_at, job.lease_token, job.lease_expires_at = "cancelled", now, None, None
            job.error = f"cancelled: the worker did not stop within {settings.cancel_grace_seconds} s"
            server_log(db, job, job.error, "warning")
            emit_event(db, "job.cancelled", job.id)
            stats["cancel_forced"] += 1
    if stats["cancel_forced"]:
        db.flush()  # the session does not autoflush: the lease check below must see these jobs as cancelled
    if allow_abandon:
        expired = db.scalars(select(Job).where(Job.status == "running", Job.lease_expires_at < now)).all()
        for job in expired:
            fail_or_retry(db, job, settings, error="worker lost: lease expired (no heartbeat)", retryable=True,
                          outcome="abandoned", now=now)
            stats["abandoned"] += 1
    waiting = db.scalars(select(Job).where(Job.status == "queued", Job.has_deps.is_(True))).all()
    for job in waiting:
        if dependencies_state(db, job) == "failed":
            job.status, job.finished_at, job.error = "failed", now, "a dependency failed, was cancelled or does not exist"
            server_log(db, job, job.error, "error")
            emit_event(db, "job.failed", job.id, error=job.error)
            stats["dependency_failed"] += 1
    if any(stats.values()):
        db.commit()
    return stats


# ------------------------------------------------------------------------------ job creation
def new_asset_id() -> str:
    return new_id("ast_")[:14]


def asset_exists(db: Session, asset_id: str) -> bool:
    return db.get(Asset, asset_id) is not None
