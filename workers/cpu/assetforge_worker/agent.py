"""Worker agent: register, heartbeat, lease, execute in an isolated subprocess, upload, complete."""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import signal
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import psutil
from assetforge_export.ai_pipeline import plan_for
from assetforge_export.pipeline import find_blender
from assetforge_export.proc import JobCancelled, SubprocessFailed, SubprocessTimeout, run_supervised
from assetforge_contract import logs
from assetforge_contract.engines import RECONSTRUCT

from .ai import AiRuntime, Cpu3dRuntime
from .client import AuthFailed, LeaseLost, ServerClient
from .config import WorkerConfig
from . import nvidia
from .policy import lease_gate, parse_active_hours
from .resources import capabilities, detect_gpus, telemetry

log = logging.getLogger("assetforge.worker")
WORKER_VERSION = "0.6.0"
UPLOAD_PARALLEL = 4


class Agent:
    def __init__(self, cfg: WorkerConfig) -> None:
        self.cfg = cfg
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        cfg.work_dir.mkdir(parents=True, exist_ok=True)
        self.blender = cfg.blender_bin or find_blender()
        self.client = ServerClient(cfg.server_url)
        self.stop = threading.Event()
        self.wake = threading.Event()  # set when a job slot frees (or on stop) so the lease loop does not sleep a full poll interval
        self.state = "enabled"
        self.queue_paused = False
        self._lock = threading.Lock()
        self.active: dict[str, threading.Event] = {}  # job_id -> cancel flag
        self.pool = None if cfg.kind == "nvidia" else ThreadPoolExecutor(max_workers=max(1, cfg.max_jobs), thread_name_prefix="job")
        self.threads: set[threading.Thread] = set()
        self.heartbeat_seconds = 10
        self.windows = parse_active_hours(cfg.active_hours)
        self.cpu_samples: deque[float] = deque(maxlen=6)
        self.gate_reason: str | None = None
        self.gpus = detect_gpus() if cfg.kind in ("intel", "hybrid") else []
        self.ai = AiRuntime(cfg.state_dir)
        self.cpu3d = Cpu3dRuntime()
        if cfg.low_priority:  # children inherit: keep other services on this host responsive
            try:
                psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)
            except (psutil.Error, OSError, AttributeError):
                log.warning("could not lower process priority")

    def _caps(self) -> dict:
        if self.cfg.kind == "nvidia":
            return {"kind": self.cfg.kind, "features": nvidia.features(self.cfg.work_dir),
                    "formats": ["glb"], "ram_total_mb": psutil.virtual_memory().total // 2**20}
        ai = self.ai.status()
        return capabilities(self.cfg, self.blender, ai, self.ai.model_rows() if ai.get("enabled") else None, self.cpu3d.status())

    def _gate(self, scan_processes: bool = True) -> str | None:
        self.cpu_samples.append(psutil.cpu_percent(interval=None))
        avg = sum(self.cpu_samples) / len(self.cpu_samples) if len(self.cpu_samples) >= 3 else None
        procs: list[str] = []
        if self.cfg.yield_to and scan_processes:  # walking every process's cmdline is costly; skipped while no slot is free
            for p in psutil.process_iter(["name", "cmdline"]):
                try:
                    procs.append(f"{p.info['name'] or ''} {' '.join(p.info['cmdline'] or [])}")
                except (psutil.Error, TypeError):
                    continue
        # The worker's own running jobs must not make the host look "busy": only gate when idle of our own work.
        with self._lock:
            own = len(self.active)
        return lease_gate(windows=self.windows, now=datetime.now(), max_host_cpu_percent=self.cfg.max_host_cpu_percent if not own else 0.0,
                          host_cpu_avg=avg, yield_patterns=self.cfg.yield_to, running_processes=procs)

    # ------------------------------------------------------------------ registration
    def _state_file(self) -> Path:
        return self.cfg.state_dir / "worker.json"

    def ensure_registered(self) -> None:
        sf = self._state_file()
        if sf.is_file():
            saved = json.loads(sf.read_text(encoding="utf-8"))
            if saved.get("server_url") == self.cfg.server_url and saved.get("name") == self.cfg.name:
                self.client.token = saved["token"]
                self.heartbeat_seconds = saved.get("heartbeat_seconds", 10)
                log.info("using saved credentials for worker %s (%s)", self.cfg.name, saved["worker_id"])
                return
        if not self.cfg.enrollment_token:
            raise SystemExit("no saved credentials and ASSETFORGE_ENROLLMENT_TOKEN is not set")
        payload = {
            "enrollment_token": self.cfg.enrollment_token, "name": self.cfg.name, "kind": self.cfg.kind,
            "hostname": platform.node() or self.cfg.name,
            "version": WORKER_VERSION, "capabilities": self._caps(),
            "limits": {"max_concurrent_jobs": self.cfg.max_jobs, "cpu_cores": self.cfg.cpu_cores,
                       "ram_mb": self.cfg.ram_mb, **({"vram_mb": v} if (v := self.ai.vram_limit_mb()) else {})},
        }
        data = self.client.register(payload)
        self.client.token = data["token"]
        self.heartbeat_seconds = data["heartbeat_seconds"]
        sf.write_text(json.dumps({"server_url": self.cfg.server_url, "name": self.cfg.name, "worker_id": data["worker_id"],
                                  "token": data["token"], "heartbeat_seconds": data["heartbeat_seconds"]}), encoding="utf-8")
        try:
            os.chmod(sf, 0o600)
        except OSError:
            pass
        log.info("registered as %s (%s)", self.cfg.name, data["worker_id"])

    # ------------------------------------------------------------------ heartbeat
    def heartbeat_loop(self) -> None:
        caps_sent = False
        beat = 0
        while not self.stop.is_set():
            try:
                with self._lock:
                    ids = list(self.active)
                body = {"telemetry": telemetry(len(ids), str(self.cfg.work_dir), self.gate_reason, self.ai.gpus() or self.gpus, self.cpu3d.telemetry()), "active_jobs": ids}
                if self.pool is None:
                    body["telemetry"]["engine_gpu"] = nvidia.sample()
                beat += 1
                if not caps_sent or beat % 6 == 0:  # re-publish: ComfyUI/models may come up or change
                    body["capabilities"] = self._caps()
                    body["version"] = WORKER_VERSION
                resp = self.client.heartbeat(body)
                caps_sent = True
                self.state = resp["state"]
                self.queue_paused = resp["queue_paused"]
                with self._lock:
                    for jid in resp.get("cancel", []) + resp.get("lost", []):
                        if jid in self.active:
                            log.warning("job cancelled or lost according to the server", extra={"job": jid})
                            self.active[jid].set()
            except AuthFailed:
                log.error("server rejected our token (worker deleted or credentials rotated); exiting")
                self.stop.set()
                os._exit(3)
            except Exception as exc:  # noqa: BLE001
                log.warning("heartbeat failed: %s", exc)
            self.stop.wait(self.heartbeat_seconds)

    # ------------------------------------------------------------------ main loop
    def run(self) -> None:
        self.ensure_registered()
        threading.Thread(target=self.heartbeat_loop, daemon=True, name="heartbeat").start()
        log.info("worker up: blender=%s max_jobs=%s cpu=%s ram=%sMB", self.blender or "none", self.cfg.max_jobs,
                 self.cfg.cpu_cores, self.cfg.ram_mb)
        while not self.stop.is_set():
            self.wake.clear()
            with self._lock:
                free = 1 if self.pool is None else self.cfg.max_jobs - len(self.active)
            self.gate_reason = self._gate(scan_processes=free > 0)
            if free > 0 and self.state == "enabled" and not self.queue_paused and self.gate_reason is None:
                try:
                    leased = self.client.lease()
                except AuthFailed:
                    log.error("token rejected; exiting")
                    return
                except Exception as exc:  # noqa: BLE001
                    log.warning("lease request failed: %s", exc)
                    leased = None
                if leased:
                    flag = threading.Event()
                    with self._lock:
                        self.active[leased["job_id"]] = flag
                    if self.pool is None:
                        self.threads = {thread for thread in self.threads if thread.is_alive()}
                        thread = threading.Thread(target=self.execute, args=(leased, flag))
                        self.threads.add(thread)
                        thread.start()
                    else:
                        self.pool.submit(self.execute, leased, flag)
                    continue
            self.wake.wait(self.cfg.poll_interval_s)
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)
        else:
            with self._lock:
                for flag in self.active.values():
                    flag.set()
            for thread in self.threads:
                thread.join()

    # ------------------------------------------------------------------ one job
    def execute(self, leased: dict, cancel: threading.Event) -> None:
        job_id, token = leased["job_id"], leased["lease_token"]
        job = leased["job"]
        started = time.monotonic()
        workdir = Path(tempfile.mkdtemp(prefix=f"{job_id}-", dir=self.cfg.work_dir))
        buf: list[dict] = []
        buf_lock = threading.Lock()
        done = threading.Event()
        plan = [{"name": n, "weight": w} for n, w in plan_for(job["job_type"])]

        def flush(first: bool = False) -> None:
            with buf_lock:
                batch, buf[:] = list(buf), []
            if not batch and not first:
                return
            try:
                resp = self.client.events(job_id, token, batch, plan=plan if first else None)
                if resp.get("cancel_requested"):
                    cancel.set()
            except LeaseLost:
                cancel.set()
            except Exception as exc:  # noqa: BLE001
                log.warning("could not send job events", extra={"job": job_id, "err": str(exc)})
                with buf_lock:
                    buf[:0] = batch  # keep for the next flush

        def flusher() -> None:
            while not done.wait(1.0):
                flush()

        def on_line(line: str) -> None:
            if line.startswith("@@WORKER "):
                ev = json.loads(line[9:])
                with buf_lock:
                    buf.append(ev if ev["type"] != "stage" else {k: ev[k] for k in ("type", "name", "status", "detail") if k in ev})
            elif line.strip():
                log.debug("job output", extra={"job": job_id, "line": line[:500]})
                with buf_lock:
                    buf.append({"type": "log", "level": "debug", "message": line[:1000]})

        try:
            flush(first=True)
            if job["job_type"].startswith("ai.") and job["requirements"].get("vram_mb", 0) > 0:
                need = job["requirements"].get("vram_mb", 0)
                free = self.ai.free_vram_mb()
                if free is not None and free < need * 0.9:  # protect other GPU users (e.g. AI Stream Clipper)
                    self._report_failure(job_id, token, f"VRAM livre insuficiente: {free} MB < {need} MB necessários "
                                         "(outro processo está usando a GPU?)", True)
                    return
            ref_id = job["params"].get("reference_id")
            if job["job_type"].startswith("ai.") and ref_id:
                self.client.download_reference(ref_id, workdir / "reference.png")
                job = {**job, "reference_path": str(workdir / "reference.png")}
            if job["job_type"] == RECONSTRUCT:
                for view, ref in job["params"]["references"].items():
                    self.client.download_reference(ref, workdir / f"{view}.png")
            if job["job_type"] == "agent.object":  # projected onto the finished model
                self.client.download_reference(job["params"]["reference_ids"][0], workdir / "picture.png")
            if job["job_type"] == "asset.prepare":
                self.client.download_master(job_id, token, workdir / "master.glb")
            if job["job_type"] == "import.mesh":
                self.client.download_input(job_id, token, workdir / "input.tar")
            (workdir / "job.json").write_text(json.dumps(job), encoding="utf-8")
            threading.Thread(target=flusher, daemon=True).start()
            log.info("job started", extra={"job": job_id, "job_type": job["job_type"], "job_name": job["name"], "attempt": leased.get("attempt")})
            cmd = [sys.executable, "-m", "assetforge_worker.run_job", str(workdir), "--engine", self.cfg.engine]
            env = {**os.environ, "PYTHONUNBUFFERED": "1", "OMP_NUM_THREADS": str(job["requirements"].get("cpu_cores", 1))}
            if self.blender:
                env["BLENDER_BIN"] = self.blender
            if job["job_type"] in ("agent.building", "agent.object"):  # the child reaches the cloud AI only through the API proxy, with this lease
                env.update(ASSETFORGE_AGENT_AI_URL=f"{self.client.base}/worker/jobs/{job_id}/ai", ASSETFORGE_AGENT_WORKER_TOKEN=self.client.token or "",
                           ASSETFORGE_AGENT_LEASE=token)
            retryable, error, quota_wait = True, None, None
            try:  # agent.object asks the AI several times and each answer takes minutes
                run_supervised(cmd, timeout=self.cfg.job_timeout_s * (4 if job["job_type"] == "agent.object" else 1), on_line=on_line, should_cancel=cancel.is_set,
                               cwd=workdir, env=env)
            except JobCancelled:
                if job["job_type"].startswith("ai."):
                    if job["params"].get("provider") in ("sf3d", "triposr"):
                        self.cpu3d.cancel(job_id)  # stop the CPU work inside the provider container
                    elif self.ai.enabled:
                        self.ai.provider().client.interrupt()  # stop the GPU work too, not only our subprocess
                done.set()
                flush()
                log.info("job cancelled", extra={"job": job_id})
                try:
                    self.client.cancelled(job_id, token)
                except LeaseLost:
                    pass
                return
            except SubprocessTimeout as exc:
                error = f"job timed out: {exc}"
            except SubprocessFailed as exc:
                err_file = workdir / "error.txt"
                error = err_file.read_text(encoding="utf-8") if err_file.is_file() else str(exc)
                retryable = exc.code != 10  # deliberate validation failures are deterministic
                if exc.code == 11 and (workdir / "quota.json").is_file():
                    quota_wait = json.loads((workdir / "quota.json").read_text(encoding="utf-8")).get("retry_after_s") or 300.0
            done.set()
            flush()
            if error:
                log.error("job failed", extra={"job": job_id, "retryable": retryable, "err": error[:300]})
                self._report_failure(job_id, token, error, retryable, quota_wait)
                return
            result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
            self._upload_all(job_id, token, result["files"], workdir / "out")
            resp = self.client.complete(job_id, token, result)
            log.info("job completed", extra={"job": job_id, "asset": resp.get("asset_id"), "version": resp.get("version"), "seconds": round(time.monotonic() - started, 1)})
        except LeaseLost as exc:
            log.warning("lease lost; results discarded", extra={"job": job_id, "err": str(exc)[:120]})
        except Exception as exc:  # noqa: BLE001
            log.exception("job crashed in the agent", extra={"job": job_id})
            self._report_failure(job_id, token, f"agent error: {type(exc).__name__}: {exc}", True)
        finally:
            if (workdir / "python.request.json").is_file():
                (workdir / "python.cancel").touch()
            done.set()
            self._release(job_id)
            shutil.rmtree(workdir, ignore_errors=True)

    def _release(self, job_id: str) -> None:
        with self._lock:
            self.active.pop(job_id, None)
        self.wake.set()

    def _upload_all(self, job_id: str, token: str, files: list[dict], out: Path) -> None:
        """Upload a result's files a few at a time; the SHA-256 the job already computed is reused instead of re-reading each file."""
        def one(f: dict) -> None:
            self.client.upload(job_id, token, f["name"], out / f["name"], sha256=f.get("sha256"))

        if len(files) <= 1:
            for f in files:
                one(f)
            return
        with ThreadPoolExecutor(max_workers=min(UPLOAD_PARALLEL, len(files)), thread_name_prefix="upload") as ex:
            for fut in [ex.submit(one, f) for f in files]:
                fut.result()  # re-raises the first failure (e.g. LeaseLost) after the others finish

    def _report_failure(self, job_id: str, token: str, error: str, retryable: bool, quota_wait_s: float | None = None) -> None:
        try:
            self.client.fail(job_id, token, error, retryable, quota_wait_s)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not report the failure", extra={"job": job_id, "err": str(exc)})


def main() -> None:
    level = os.environ.get("ASSETFORGE_LOG_LEVEL") or os.environ.get("LOG_LEVEL") or "INFO"
    logs.setup_logging("assetforge-worker", level, os.environ.get("ASSETFORGE_LOG_JSON", "").lower() in ("1", "true", "yes"))
    agent = Agent(WorkerConfig.from_env())
    signal.signal(signal.SIGINT, lambda *_: (agent.stop.set(), agent.wake.set()))
    try:
        signal.signal(signal.SIGTERM, lambda *_: (agent.stop.set(), agent.wake.set()))
    except (AttributeError, ValueError):
        pass
    agent.run()


if __name__ == "__main__":
    main()
