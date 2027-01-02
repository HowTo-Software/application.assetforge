"""``agent.object``: an AI builds the thing in a picture by writing a Blender script (write -> build -> render -> compare -> correct).

The AI is reached only through the API's worker proxy, which holds the gateway key. Its script runs in the sandbox (``sandbox.py``), never in
this process, and everything it leaves behind is measured again before it is delivered. The round with the best score is the result; the picture,
when it is a cut-out, is then projected onto it.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import shutil
import sys
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import assetforge_contract
import assetforge_procedural
import assetforge_validation
import numpy as np
from assetforge_contract import AssetManifest, LodInfo, ObjectParams, ValidationCheck, ValidationReport
from assetforge_vision import llm_object
from PIL import Image

from . import sandbox
from .agent_pipeline import AiCall, Emit, proxy_ai_call
from .pipeline import PipelineError, QuotaWait, _file_entry, find_blender

log = logging.getLogger("assetforge.object_agent")
JOB_TYPE = "agent.object"
GENERATOR_VERSION = "1.0.0"
OBJECT_PLAN: list[tuple[str, float]] = [("ai_code", 20), ("agent_loop", 72), ("validate_outputs", 4), ("package", 4)]
RUNNER, MEASURE = (Path(__file__).with_name(name) for name in ("object_runner.py", "object_measure.py"))
PACKAGES = [Path(package.__file__).parents[1] for package in (assetforge_validation, assetforge_procedural, assetforge_contract)]  # what the measuring imports
VIEWS = ("reference", "three_quarter", "back")  # the first from where the reference picture was taken
REPAIRS = 3  # scripts that fail to build, in a row, before the round is given up
RENDER_SIZE, RENDER_SAMPLES = 512, 24
# With an outline this close, more rounds cost minutes each and did not improve the model in the trials
GOOD_OUTLINE, GOOD_SCORE = 0.92, 6.0


@dataclass
class Round:
    code: str
    model: Path
    thumbnail: Path
    triangles: int
    size_m: tuple[float, float, float]
    facts: str
    views: list[Path]
    camera: tuple[float, float]
    validation: dict
    score: float = 0.0
    issues: list[str] = field(default_factory=list)
    outline: float = 0.0  # measured, not an opinion: decides between rounds with the same score


def _json(path: Path) -> dict:
    """A file from the sandbox: only its start is read, whatever its size."""
    try:
        with path.open("rb") as f:
            data = json.loads(f.read(100_000))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _tail(folder: Path) -> str:
    try:
        with (folder / "output.log").open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 1500))
            return f.read(1500).decode("utf-8", "replace")
    except OSError:
        return ""


class Workshop:
    """Builds and renders one script at a time, each in a folder of its own. Everything that touches what a script made runs in the sandbox."""

    def __init__(self, root: Path, blender: str, budget: int, threads: int, timeout: float, size: int, samples: int,
                 outline: np.ndarray | None = None) -> None:
        self.root, self.blender, self.budget, self.threads, self.timeout, self.size, self.samples = root, blender, budget, threads, timeout, size, samples
        self.outline = outline  # of the picture, for the helper cut()
        self.count = 0

    def _folder(self) -> Path:
        self.count += 1
        folder = self.root / f"build{self.count}"
        folder.mkdir(parents=True)
        return folder

    def _blender(self, folder: Path, *args: str) -> None:
        code = sandbox.run(folder, self.timeout, [RUNNER, Path(sandbox.__file__)], [
            self.blender, "-b", "--factory-startup", "--threads", str(self.threads), "--python-exit-code", "1", "--python", str(RUNNER), "--", *args])
        if code:
            raise ValueError(f"Blender stopped ({code}): {_tail(folder)}")

    def _measure(self, folder: Path, name: str) -> dict:
        """Raises ValueError when the file is not a usable model."""
        (folder / "measure.json").unlink(missing_ok=True)
        code = sandbox.run(folder, self.timeout, [MEASURE, *PACKAGES, Path(sys.prefix), Path(sys.base_prefix)],
                           [sys.executable, "-I", str(MEASURE), name, *map(str, PACKAGES)])
        found = _json(folder / "measure.json")
        if code or not found or found.get("problem"):
            log.warning("a GLB could not be used (%s): %s", code, found.get("problem") or _tail(folder)[-500:])
            raise ValueError(str(found.get("problem") or "the GLB could not be read"))
        return found

    def _render(self, folder: Path, name: str, camera: tuple[float, float]) -> list[Path]:
        for view in VIEWS:
            (folder / f"view_{view}.png").unlink(missing_ok=True)
        self._blender(folder, "render", name, str(self.size), str(self.samples), *map(str, camera))
        return [_view(folder, view, self.size) for view in VIEWS]

    def build(self, code: str, camera: tuple[float, float]) -> Round:
        """Raises ValueError with what the AI needs to know to fix its script."""
        if problem := llm_object.check_code(code):
            raise ValueError(problem)
        folder = self._folder()
        (folder / "asset.py").write_text(code, encoding="utf-8")
        if self.outline is not None:
            np.save(folder / "outline.npy", self.outline)
        try:
            self._blender(folder, "build", "asset.py", str(self.budget))
            report = _json(folder / "report.json")
            if not report.get("ok"):
                raise ValueError(str(report.get("error") or "the script stopped without a result")[:2000])
            found = self._measure(folder, "model.glb")
            triangles, size = int(found["triangles"]), tuple(found["size"])
            if triangles > self.budget:
                raise ValueError(f"{triangles} triangles, the limit is {self.budget}")
            if not 0.002 <= max(size) <= 200:
                raise ValueError(f"the object is {max(size):.4f} m large; use metres and its real size")
            views = self._render(folder, "model.glb", camera)
        except sandbox.LimitReached as exc:
            raise ValueError(f"the script was stopped: {exc}") from exc
        notes = [str(n)[:200] for n in report.get("notes") or []][:10] if isinstance(report.get("notes"), list) else []
        facts = "; ".join([f"{triangles} triangles", f"{size[0]:.3f} m wide, {size[2]:.3f} m deep, {size[1]:.3f} m high", *notes])
        return Round(code, folder / "model.glb", views[VIEWS.index("three_quarter")], triangles, size, facts, views, camera, found["validation"])

    def project(self, best: Round, picture: Path) -> bool:
        """The picture on the model of ``best``, in a folder of its own. False when it has a background or anything goes wrong: then the plain model stays."""
        try:
            crop = llm_object.projection(picture.read_bytes())
            if crop is None:
                return False
            folder = self._folder()
            crop.save(folder / "picture.png")
            shutil.copyfile(best.model, folder / "model.glb")
            self._blender(folder, "texture", "model.glb", "picture.png", *map(str, best.camera))
            found = self._measure(folder, "textured.glb")
            # Blender leaves out double faces when it loads the model again
            if not best.triangles * 0.98 <= found["triangles"] <= best.triangles:
                raise ValueError(f"{found['triangles']} triangles instead of {best.triangles}")
            best.thumbnail = self._render(folder, "textured.glb", best.camera)[VIEWS.index("three_quarter")]
        except (OSError, ValueError, sandbox.LimitReached) as exc:
            log.warning("the picture could not be projected: %s", exc)
            return False
        best.model, best.validation, best.triangles = folder / "textured.glb", found["validation"], int(found["triangles"])
        return True


SAMPLE = """m = mat("m", "#808080")
box("a", (0.1, 0.1, 0.1), material=m, bevel=0.005)
lathe("b", [(0.02, 0), (0.05, 0.01), (0.05, 0.05), (0.02, 0.06), (0.02, 0)], (0, 0, 0.05), m)
plate("c", [(-0.05, 0), (0.05, 0), (0.05, 0.05), (0, 0.08), (-0.05, 0.05)], 0.01, material=m)
tube("d", [(0, 0, 0), (0.05, 0, 0.05), (0.1, 0, 0), (0.15, 0, 0.05)], 0.01, m)
tilt(10)"""


@lru_cache(maxsize=2)
def ready(blender: str) -> bool:
    """Whether this worker can take the job: the real Blender builds, measures and renders a small model in the real sandbox, once."""
    if not sandbox.available():
        return False
    with tempfile.TemporaryDirectory() as folder:
        try:
            Workshop(Path(folder), blender, 10_000, 2, 120.0, size=32, samples=1).build(SAMPLE, (0.0, 0.0))
        except (ValueError, OSError, sandbox.NotStarted) as exc:
            log.warning("agent.object is not offered: %s", exc)
            return False
    return True


def _view(folder: Path, name: str, size: int) -> Path:
    """Blender writes the time of day into its PNGs. Saved again, the same model gives the same bytes, so the API's cache recognises it."""
    out = folder / f"{name}.png"
    try:
        with Image.open(folder / f"view_{name}.png", formats=["PNG"]) as image:
            if image.size != (size, size):
                raise ValueError("the render has the wrong size")
            image.convert("RGBA").save(out)
    except OSError as exc:
        raise ValueError("the model could not be rendered") from exc
    return out


def _camera(answer: dict) -> tuple[float, float]:
    try:
        around, above = float(answer.get("camera_around") or 0), float(answer.get("camera_above") or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0
    return (max(-90.0, min(90.0, around)), max(-20.0, min(90.0, above))) if math.isfinite(around + above) else (0.0, 0.0)


def run_object_job(job: dict, workdir: Path, emit: Emit, ai: AiCall | None = None, *, blender_bin: str | None = None, threads: int = 2,
                   blender_timeout: float = 300.0) -> dict:
    params = ObjectParams.model_validate(job["params"])
    blender = blender_bin or find_blender()
    if not blender:
        raise PipelineError("agent.object needs Blender")
    if not sandbox.available():
        raise PipelineError("agent.object needs a Linux kernel with Landlock: without the sandbox no script of an AI is run")
    ai = ai or proxy_ai_call(emit)
    picture = workdir / "picture.png"
    outline = llm_object.outline_grid(picture.read_bytes()) if picture.is_file() else None
    shop = Workshop(workdir / "builds", blender, params.polygon_budget, max(1, threads), min(blender_timeout, 300.0), RENDER_SIZE, RENDER_SAMPLES, outline)
    target = params.target_score if params.target_score is not None else 8.0
    corrections = params.max_iterations if params.max_iterations is not None else 3
    models: set[str] = set()
    refs = {"reference_ids": params.reference_ids, "polygon_budget": params.polygon_budget}

    def stage(name: str, status: str, **extra: Any) -> None:
        emit({"type": "stage", "name": name, "status": status, **extra})

    def tell(message: str, level: str = "info") -> None:
        emit({"type": "log", "level": level, "message": message})

    def ask(task: str, **body: Any) -> dict:
        reply = ai({"task": task, **refs, **body})
        models.add(str(reply.get("model")))
        tell(f"IA: {task} via {reply.get('provider')}/{reply.get('model')}{' (cache)' if reply.get('cached') else ''} tokens={reply.get('total_tokens', 0)}")
        return {**reply["data"], "outline": reply.get("outline_match") or 0.0} if isinstance(reply.get("data"), dict) else {}

    def ask_again(task: str, **body: Any) -> dict:
        """An answer that could not be used (too long, for example) gets one more try."""
        try:
            return ask(task, **body)
        except QuotaWait:
            raise
        except PipelineError as exc:
            tell(f"{exc}; nova tentativa", "warning")
            return ask(task, **body)

    def build(answer: dict) -> Round:
        for attempt in range(1, REPAIRS + 1):
            code = str(answer.get("code") or "")
            try:
                return shop.build(code, _camera(answer))
            except ValueError as exc:
                error = str(exc)
                tell(f"o script não montou (tentativa {attempt}): {error[:400]}", "warning")
            if attempt < REPAIRS:
                answer = ask("object_code", subject=params.subject or job["name"], error=error[:2000], code=code[:llm_object.MAX_CODE])
        raise PipelineError(f"the AI could not write a script that builds: {error[:600]}")

    stage("ai_code", "start")
    current = build(ask_again("object_code", subject=params.subject or job["name"]))
    stage("ai_code", "done", detail=f"{current.triangles} triângulos")

    stage("agent_loop", "start")
    rounds: list[Round] = []
    while True:
        try:
            review = ask_again("object_review", renders_b64=[base64.b64encode(v.read_bytes()).decode("ascii") for v in current.views], code=current.code, facts=current.facts)
        except QuotaWait:
            raise
        except PipelineError as exc:
            if not rounds:
                raise
            tell(str(exc), "warning")  # the rounds before it are good enough to deliver
            break
        try:
            current.score = min(10.0, max(0.0, float(review.get("score") or 0)))
        except (TypeError, ValueError):
            current.score = 0.0
        current.issues = [str(i)[:300] for i in review.get("issues") or []][:12] if isinstance(review.get("issues"), list) else []
        current.outline = float(review.get("outline") or 0.0)
        rounds.append(current)
        tell(f"rodada {len(rounds)}: nota {current.score:.1f}/10, contorno {current.outline:.0%}; {'; '.join(current.issues[:3])}")
        best = max(rounds, key=lambda r: (r.score, r.outline))
        if best.score >= target or (best.outline >= GOOD_OUTLINE and best.score >= GOOD_SCORE) or len(rounds) > corrections:
            break
        try:
            current = build(review)
        except QuotaWait:
            raise
        except PipelineError as exc:  # a correction that never builds does not spoil the rounds before it
            tell(str(exc), "warning")
            break
    projected = outline is not None and shop.project(best, picture)
    if projected:
        tell("a imagem foi projetada no modelo")
    elif outline is None:
        tell("o modelo fica em cores lisas (a imagem não é um recorte)")
    else:
        tell("o modelo fica em cores lisas: não foi possível projetar a imagem", "warning")
    stage("agent_loop", "done", detail=f"melhor nota {best.score:.1f}/10 em {len(rounds)} rodada(s)")
    return _deliver(job, params, workdir / "out", rounds, best, target, sorted(models), projected, outline, stage)


def _deliver(job: dict, params: ObjectParams, out: Path, rounds: list[Round], best: Round, target: float, models: list[str], projected: bool,
             outline: np.ndarray | None, stage: Callable[..., None]) -> dict:
    stage("validate_outputs", "start")
    (out / "agent").mkdir(parents=True)
    shutil.copyfile(best.model, out / "model.glb")
    shutil.copyfile(best.thumbnail, out / "thumbnail.png")
    # with the outline, which cut() reads, the script can be run again. JSON, because the API takes no scripts as files of an asset
    (out / "agent" / "script.json").write_text(json.dumps({
        "code": best.code, "outline": None if outline is None else np.round(outline, 3).tolist()}), encoding="utf-8")
    history = []
    for n, r in enumerate(rounds):
        renders = []
        for view in r.views:
            target_file = out / "agent" / f"iter{n}" / view.name
            target_file.parent.mkdir(exist_ok=True)
            shutil.copyfile(view, target_file)
            renders.append(target_file.relative_to(out).as_posix())
        history.append({"iteration": n, "score": r.score, "outline_match": round(r.outline, 3), "issues": r.issues, "triangles": r.triangles, "renders": renders})
    (out / "agent" / "history.json").write_text(json.dumps({"best_score": best.score, "target_score": target, "rounds": history}, indent=2), encoding="utf-8")
    report = ValidationReport.model_validate(best.validation)
    report.checks.append(ValidationCheck(name="likeness", status="pass" if best.score >= target else "warn",
                                         detail=f"the AI gives {best.score:.1f} of 10, the goal is {target:.1f}"))
    report.metrics.update(agent_best_score=best.score, agent_rounds=len(rounds), engine="blender")
    (out / "validation.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    stage("validate_outputs", "done")

    stage("package", "start")
    roles = {".glb": ("interchange", "glb"), ".png": ("preview", "png"), ".json": ("report", "json")}
    files = [_file_entry(p, out, *roles[p.suffix]) for p in sorted(out.rglob("*")) if p.is_file()]
    x, y, z = best.size_m
    manifest = AssetManifest(
        asset_id=job["asset_id"], name=job["name"], category=params.category, version=int(job.get("version", 1)), art_profile="", seed=0,
        generator_id=JOB_TYPE, generator_version=GENERATOR_VERSION, ai_model=", ".join(models) or None, quality_profile=str(job.get("quality_profile", "")),
        dimensions_m=(x, y, z), footprint_m=(x, z), bounding_box=((-x / 2, 0, -z / 2), (x / 2, y, z / 2)),
        lods=[LodInfo(level=0, triangles=best.triangles, file="model.glb")], triangle_count=best.triangles, triangle_budget=(0, params.polygon_budget),
        license="Model written by an AI from a reference picture; the rights of the picture apply",
        provenance={"generator": f"{JOB_TYPE}@{GENERATOR_VERSION}", "prompts": llm_object.PROMPT_VERSION, "job_id": str(job.get("job_id", ""))},
        engine="blender", generation_params={**params.model_dump(mode="json"), "best_score": best.score, "rounds": len(rounds), "picture_projected": projected},
        files=files, created_at=datetime.now(UTC))
    (out / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    package = out / f"{job['asset_id']}_v{manifest.version}.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in (*files, _file_entry(out / "manifest.json", out, "metadata", "json")):
            archive.write(out / entry.name, entry.name)
    files += [_file_entry(out / "manifest.json", out, "metadata", "json"), _file_entry(package, out, "package", "zip")]
    stage("package", "done")
    return {"files": [f.model_dump() for f in files], "manifest": json.loads((out / "manifest.json").read_text(encoding="utf-8")),
            "validation": json.loads(report.model_dump_json()), "engine": "blender", "triangle_count": best.triangles}