"""Child process entry point: runs ONE job in an isolated interpreter and temp directory.

Usage: python -m assetforge_worker.run_job <workdir> [--engine auto|trimesh|blender]
Reads <workdir>/job.json, writes <workdir>/result.json and streams JSON-line events on stdout.
Exit codes: 0 success, 10 deliberate pipeline failure (do not retry), 11 cloud-AI quota exhausted (re-queue later), 1 unexpected error.

The job document is validated by pydantic models inside the pipeline; no code from the job or from
uploaded files is ever executed. ``agent.object`` runs scripts that an AI wrote, only inside ``assetforge_export.sandbox``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path

from assetforge_contract.engines import RECONSTRUCT, TEXT_REFERENCE
from assetforge_export.pipeline import PipelineError, QuotaWait, run_building_job


def emit(event: dict) -> None:
    print("@@WORKER " + json.dumps(event), flush=True)


def _blender_timeout() -> float:
    return float(os.environ.get("ASSETFORGE_BLENDER_TIMEOUT", "900"))


# Each runner imports its own engine, so a worker only needs the packages of the jobs it takes.
def _reference(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from .engine_job import run_reference_job

    return run_reference_job(job, workdir, emit)


def _reconstruction(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from .engine_job import run_reconstruction

    return run_reconstruction(job, workdir, emit, threads)


def _preparation(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from .preparation import run_preparation

    return run_preparation(job, workdir, emit, threads)


def _import(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from assetforge_export.mesh_import import run_import_job

    try:
        return run_import_job(job, workdir, emit)
    except ValueError as exc:  # the file itself cannot be used: retrying elsewhere would fail the same way
        raise PipelineError(str(exc)) from exc


def _agent(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from assetforge_export.agent_pipeline import run_agent_job

    return run_agent_job(job, workdir, emit, blender_bin=os.environ.get("BLENDER_BIN") or None, threads=threads, blender_timeout=_blender_timeout())


def _object(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from assetforge_export.object_pipeline import run_object_job

    return run_object_job(job, workdir, emit, blender_bin=os.environ.get("BLENDER_BIN") or None, threads=threads, blender_timeout=_blender_timeout())


def _generative(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    from assetforge_export.ai_pipeline import run_ai_job

    name = job["params"].get("provider", "sf3d")
    if name in ("sf3d", "triposr"):
        from assetforge_cpu3d import CpuProvider, parse_providers_env

        url = parse_providers_env(os.environ.get("ASSETFORGE_CPU3D_PROVIDERS", "")).get(name)
        if not url:
            raise PipelineError(f"provider {name!r} is not configured on this worker (ASSETFORGE_CPU3D_PROVIDERS)")
        provider = CpuProvider(name, url)
    else:
        from assetforge_intel_ai import IntelAIProvider

        url = os.environ.get("ASSETFORGE_COMFYUI_URL")
        if not url or os.environ.get("ASSETFORGE_ENABLE_INTEL_AI", "0") not in ("1", "true", "yes"):
            raise PipelineError("the Intel/ComfyUI integration is disabled on this worker")
        models = os.environ.get("ASSETFORGE_AI_MODELS_DIR")
        provider = IntelAIProvider(url, models_dir=Path(models) if models else None)
    return run_ai_job(job, workdir, emit, provider, blender_bin=os.environ.get("BLENDER_BIN") or None, threads=threads, blender_timeout=_blender_timeout())


def _building(job: dict, workdir: Path, engine: str, threads: int) -> dict:
    return run_building_job(job, workdir, emit, engine=engine, threads=threads, blender_bin=os.environ.get("BLENDER_BIN") or None,
                            blender_timeout=_blender_timeout())


RUNNERS: dict[str, Callable[[dict, Path, str, int], dict]] = {
    TEXT_REFERENCE: _reference, RECONSTRUCT: _reconstruction, "asset.prepare": _preparation, "import.mesh": _import,
    "agent.building": _agent, "agent.object": _object, "procedural.building": _building,
}


def runner_for(job_type: str) -> Callable[[dict, Path, str, int], dict]:
    if job_type in RUNNERS:
        return RUNNERS[job_type]
    if job_type.startswith("ai."):
        return _generative
    raise PipelineError(f"unsupported job type {job_type!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one job")
    parser.add_argument("workdir", type=Path)
    parser.add_argument("--engine", default="auto")
    args = parser.parse_args()
    workdir: Path = args.workdir
    job = json.loads((workdir / "job.json").read_text(encoding="utf-8"))
    threads = int(job.get("requirements", {}).get("cpu_cores", 1))
    try:
        result = runner_for(job["job_type"])(job, workdir, args.engine, threads)
        (workdir / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return 0
    except QuotaWait as exc:  # not a failure: the parent re-queues the job until the AI answers again
        emit({"type": "log", "level": "warning", "message": str(exc)})
        (workdir / "error.txt").write_text(str(exc), encoding="utf-8")
        (workdir / "quota.json").write_text(json.dumps({"retry_after_s": exc.retry_after_s}), encoding="utf-8")
        return 11
    except PipelineError as exc:
        emit({"type": "log", "level": "error", "message": str(exc)})
        (workdir / "error.txt").write_text(str(exc), encoding="utf-8")
        return 10
    except Exception as exc:  # noqa: BLE001
        emit({"type": "log", "level": "error", "message": traceback.format_exc()[-1800:]})
        (workdir / "error.txt").write_text(f"{type(exc).__name__}: {exc}", encoding="utf-8")
        return 1


if __name__ == "__main__":
    sys.exit(main())
