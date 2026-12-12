"""Resource accounting for the experimental queue. Memory values are MiB."""

from datetime import timedelta
from math import ceil
from statistics import median

from assetforge_contract.engines import TEXT_REFERENCE
from sqlalchemy import or_, select

from ..models import Job, JobAttempt


def estimate(params: dict, unified: bool) -> dict:
    engine = params["engine"]
    category = params["category"]
    resolution = params["resolution"]
    density = max(0.5, resolution / 1024)
    detail = max(1.0, params["max_tokens"] / 49152) ** 0.45
    if params.get("skip_decimation"):
        detail *= 1.4
    texture = max(1.0, params["texture_size"] / 4096) ** 2
    baseline = {"npc": 4900, "building": 9300, "vehicle": 8900, "prop": 6400}[category]
    if engine == "pixal3d-python":
        return {"vram_mb": 0, "ram_mb": ceil(53000 * density**1.15 * max(1, texture**0.3)),
                "cpu_cores": 2, "expected_seconds": ceil(400 * density**2)}
    vram = ceil(baseline * density**1.65 * detail + (texture - 1) * 950)
    ram = ceil((vram * 1.3 + 4300) if unified else (2700 + vram * 0.60))
    seconds = ceil((90 if category == "npc" else 230) * density**2 * max(1, detail**0.4) * texture**0.15)
    if params.get("prompt"):
        ram = max(ram, 48000 if unified else 18000)
        vram = max(vram, 32000)
        seconds += 120
    return {"vram_mb": 0 if unified else vram, "ram_mb": ram, "cpu_cores": 1, "expected_seconds": seconds}


def estimate_reference(unified: bool) -> dict:
    return {"vram_mb": 0 if unified else 18000, "ram_mb": 48000 if unified else 18000,
            "cpu_cores": 1, "expected_seconds": 120}


MIN_SAMPLES = 4
GAIN = 1.05  # running one more job at a time must raise the jobs/hour by at least 5% to be worth the extra memory pressure


def concurrency_profile(db, worker_id: str, job_type: str, now, hours: int = 24) -> dict[int, dict]:
    """What this worker really achieved at each level of parallelism over the last ``hours``: for every finished attempt of ``job_type`` the most jobs it ever
    shared the worker with, grouped by that level -> {level: {"n", "failed", "median_seconds", "jobs_per_hour"}}. ``jobs_per_hour`` is the throughput of the
    jobs that SUCCEEDED (a level that crashes jobs is not a fast level), so it already discounts the failures."""
    since = now - timedelta(hours=hours)
    spans = db.execute(select(JobAttempt.started_at, JobAttempt.finished_at, JobAttempt.outcome, Job.job_type)
                       .join(Job, Job.id == JobAttempt.job_id)
                       .where(JobAttempt.worker_id == worker_id, or_(JobAttempt.finished_at.is_(None), JobAttempt.finished_at >= since))
                       .order_by(JobAttempt.id.desc()).limit(400)).all()
    ends = [(s, f or now) for s, f, _, _ in spans]
    ok: dict[int, list[float]] = {}
    failed: dict[int, int] = {}
    for (s, f, outcome, kind), (_, end) in zip(spans, ends, strict=True):
        if kind != job_type or f is None or outcome not in ("succeeded", "failed", "abandoned"):
            continue
        starts = [s] + [os_ for os_, oe in ends if s < os_ < end and oe > os_]
        level = max(1, max(sum(1 for os_, oe in ends if os_ <= t < oe) for t in starts))
        if outcome == "succeeded":
            ok.setdefault(level, []).append((f - s).total_seconds())
        else:
            failed[level] = failed.get(level, 0) + 1
    out = {}
    for k in set(ok) | set(failed):
        n, bad = len(ok.get(k, [])), failed.get(k, 0)
        med = median(ok[k]) if n else 0.0
        out[k] = {"n": n, "failed": bad, "median_seconds": med,
                  "jobs_per_hour": 3600 * k / max(1.0, med) * n / (n + bad) if n else 0.0}
    return out


def parallel_gate(db, job, worker, running: list, now, max_parallel: int) -> str | None:
    """Why one more job must NOT start on this GPU right now although memory would allow it (None = go ahead). It is a throughput governor: it lets the
    parallelism grow while measured jobs/hour keep rising and stops where it does not (a saturated GPU gains nothing from more jobs, and a level that
    crashes jobs loses throughput to the retries)."""
    k = len(running)
    if k == 0:
        return None
    if k >= max(1, max_parallel):
        return f"limite de {max(1, max_parallel)} job(s) simultâneo(s) nesta GPU"
    profile = concurrency_profile(db, worker.id, job.job_type, now)
    lower, upper = profile.get(k), profile.get(k + 1)
    if lower and upper and lower["n"] + lower["failed"] >= MIN_SAMPLES and upper["n"] + upper["failed"] >= MIN_SAMPLES \
            and upper["jobs_per_hour"] < GAIN * lower["jobs_per_hour"]:
        broke = f", {upper['failed']} falha(s)" if upper["failed"] else ""
        return (f"rodar {k + 1} ao mesmo tempo não aumentou a vazão ({upper['jobs_per_hour']:.0f} contra {lower['jobs_per_hour']:.0f} jobs/h{broke}); "
                f"mantendo {k}")
    return None


def admission(db, job, worker, running: list[Job], now, max_parallel: int = 4) -> tuple[dict | None, str | None]:
    sample = (worker.telemetry or {}).get("engine_gpu") or {}
    available = sample.get("ram_available_mb")
    total = sample.get("ram_total_mb")
    temp = sample.get("temperature_c")
    if (not worker.last_heartbeat or worker.last_heartbeat < now - timedelta(seconds=30)
            or type(available) is not int or type(total) is not int):
        return None, "aguardando telemetria do worker"
    if temp is None or temp >= 82:
        return None, "temperatura indisponível ou acima da margem térmica"
    unified = sample.get("unified") is True
    params = job.params
    reference = job.job_type == TEXT_REFERENCE
    need = estimate_reference(unified) if reference else estimate(params, unified)
    attempts = db.execute(
        select(JobAttempt, Job).join(Job, JobAttempt.job_id == Job.id)
        .where(JobAttempt.worker_id == worker.id, Job.job_type == job.job_type, Job.category == job.category,
               JobAttempt.finished_at.is_not(None))
        .order_by(JobAttempt.finished_at.desc()).limit(36)
    ).all()
    matched = [(attempt, previous) for attempt, previous in attempts
               if reference or (previous.params.get("engine") == params["engine"]
               and previous.params.get("resolution") == params["resolution"]
               and bool(previous.params.get("prompt")) == bool(params.get("prompt"))
               and bool(previous.params.get("skip_decimation")) == bool(params.get("skip_decimation"))
               and previous.params.get("max_tokens", 0) >= params["max_tokens"]
               and previous.params.get("texture_size", 0) >= params["texture_size"])]
    observed_seconds = []
    observed = {"ram_mb": [], "vram_mb": []}
    for attempt, previous in matched:
        if attempt.outcome == "succeeded":
            stats = (previous.result or {}).get("engine_runtime") or {}
            overlapping = db.scalar(select(JobAttempt.id).where(
                JobAttempt.id != attempt.id, JobAttempt.worker_id == worker.id,
                JobAttempt.started_at < attempt.finished_at,
                or_(JobAttempt.finished_at.is_(None), JobAttempt.finished_at > attempt.started_at),
            ).limit(1))
            # Host-wide deltas cannot describe a single job during overlapping runs.
            if overlapping is None:
                for resource, key in (("ram_mb", "host_ram_delta_mb"), ("vram_mb", "gpu_delta_mb")):
                    if need[resource] and type(stats.get(key)) is int:
                        observed[resource].append(stats[key])
            duration = max(1, ceil((attempt.finished_at - attempt.started_at).total_seconds()))
            observed_seconds.append(duration)
            need["expected_seconds"] = max(need["expected_seconds"], duration)
    for resource, values in observed.items():
        if values:
            # Few samples: trust the worst one. Many: the 80th percentile, so a single outlier run no longer reserves a whole GPU for every later job
            # (a wrong guess is cheap: a failure raises the estimate again below and the job is retried).
            values.sort()
            basis = values[-1] if len(values) < 5 else values[min(len(values) - 1, ceil(0.8 * len(values)) - 1)]
            need[resource] = max(need[resource], ceil(basis * 1.12))
    if observed_seconds:
        need["historical_seconds"] = ceil(median(observed_seconds[:10]))
    failures = [attempt for attempt, _ in matched[:4] if attempt.outcome in {"failed", "abandoned"}]
    if failures and failures[0].finished_at >= now - timedelta(seconds=min(need["expected_seconds"], 300)):
        return None, "o motor está em recuperação após falha recente"
    recent_failures = sum(f.finished_at >= now - timedelta(minutes=30) for f in failures)
    if recent_failures:
        for resource in ("ram_mb", "vram_mb"):
            need[resource] = ceil(need[resource] * (1 + 0.15 * recent_failures))
    unseen = [j for j in running if j.started_at and j.started_at >= worker.last_heartbeat]

    def fits(resource, free, capacity, margin):
        if not all(type(x) is int for x in (free, capacity)):
            return False
        held = sum((j.requirements or {}).get(resource, 0) for j in running)
        pending = sum((j.requirements or {}).get(resource, 0) for j in unseen)
        return need[resource] <= min(free - pending, capacity - held) - margin

    ram_margin = 12288 if unified else max(2048, total // 18)
    busy = f"GPU ocupada com {len(running)} job(s) em execução; este entra quando terminar. " if running else ""
    if not fits("ram_mb", available, total, ram_margin):
        return None, (busy + f"RAM insuficiente: {available // 1024} GB livres, precisa de {(need['ram_mb'] + ram_margin) // 1024} GB "
                      f"(inclui a margem de segurança)")
    if not unified:
        capacity = sample.get("vram_total_mb")
        free = sample.get("vram_free_mb")
        # Keep space for established services. Increased utilization adds margin
        # but does not impose a categorical concurrency limit.
        margin = max(2048, (capacity or 0) // 6)
        if (sample.get("utilization_percent") or 0) >= 95 and need["expected_seconds"] > 200:
            margin += 768
        if not fits("vram_mb", free, capacity, margin):
            return None, (busy + f"VRAM insuficiente: {(free or 0) // 1024} GB livres, precisa de "
                          f"{(need['vram_mb'] + margin) // 1024} GB (inclui a margem de segurança)")
    held_back = parallel_gate(db, job, worker, running, now, max_parallel)
    if held_back:
        return None, busy + held_back
    return {**job.requirements, **need}, None
