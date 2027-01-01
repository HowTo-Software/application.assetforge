"""``agent.object``: an AI builds the thing in a picture by writing a Blender script (write -> build -> render -> compare -> correct).

The AI is reached only through the API's worker proxy, which holds the gateway key. Its script runs in the sandbox (``sandbox.py``), never in
this process, and everything it leaves behind is measured again here before it is delivered. The round with the best score is the result; the picture,
when it is a cut-out, is then projected onto it.
"""

from __future__ import annotations

import base64
import json
import math
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from assetforge_contract import AssetManifest, LodInfo, ObjectParams, ValidationCheck
from assetforge_validation import validate_glb
from assetforge_validation.glb_checks import read_glb_json
from assetforge_vision import llm_object
from PIL import Image

from . import sandbox
from .agent_pipeline import AiCall, Emit, proxy_ai_call
from .pipeline import PipelineError, QuotaWait, _file_entry, find_blender
from .proc import SubprocessFailed, SubprocessTimeout, run_supervised

JOB_TYPE = "agent.object"
GENERATOR_VERSION = "1.0.0"
OBJECT_PLAN: list[tuple[str, float]] = [("ai_code", 20), ("agent_loop", 72), ("validate_outputs", 4), ("package", 4)]
RUNNER = Path(__file__).with_name("object_runner.py")
VIEWS = ("reference", "three_quarter", "back")  # the first from where the reference picture was taken
REPAIRS = 3  # scripts that fail to build, in a row, before the round is given up
RENDER_SIZE, RENDER_SAMPLES = 512, 24


@dataclass
class Round:
    code: str
    folder: Path
    triangles: int
    size_m: tuple[float, float, float]
    facts: str
    views: list[Path]
    camera: tuple[float, float]
    score: float = 0.0
    issues: list[str] = field(default_factory=list)
    outline: float = 0.0  # measured, not an opinion: decides between rounds with the same score


def _glb_problem(path: Path) -> str:
    """The script could write any file called model.glb: accept one only when it is complete in itself."""
    if not path.is_file() or path.is_symlink():
        return "no model.glb"
    try:
        doc, _ = read_glb_json(path)
    except (ValueError, UnicodeDecodeError) as exc:
        return f"broken GLB: {exc}"
    if any("uri" in entry for kind in ("buffers", "images") for entry in doc.get(kind, [])):
        return "the GLB points to other files"
    return ""


def _report(folder: Path) -> dict:
    try:
        raw = (folder / "report.json").read_bytes()[:20_000]
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _tail(folder: Path) -> str:
    try:
        with (folder / "output.log").open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 1500))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


class Workshop:
    """Builds and renders one script at a time, each in a folder of its own."""

    def __init__(self, root: Path, blender: str, budget: int, threads: int, timeout: float) -> None:
        self.root, self.blender, self.budget, self.threads, self.timeout = root, blender, budget, threads, timeout
        self.count = 0

    def _blender(self, folder: Path, *args: str) -> None:
        cmd = [self.blender, "-b", "--factory-startup", "--threads", str(self.threads), "--python", str(RUNNER), "--", *args]
        try:
            run_supervised(sandbox.command(folder, self.timeout, [RUNNER], cmd), timeout=self.timeout, cwd=folder)
        except SubprocessFailed as exc:
            if exc.tail.strip():  # Blender's own output goes to a file: this is the launcher, and not the fault of the script
                raise RuntimeError(f"the sandbox did not start: {exc.tail[-400:]}") from exc
            raise

    def build(self, code: str, camera: tuple[float, float]) -> Round:
        """Raises ValueError with what the AI needs to know to fix its script."""
        if problem := llm_object.check_code(code):
            raise ValueError(problem)
        self.count += 1
        folder = self.root / f"build{self.count}"
        folder.mkdir(parents=True)
        (folder / "asset.py").write_text(code, encoding="utf-8")
        try:
            self._blender(folder, "build", "asset.py", str(self.budget))
        except SubprocessTimeout as exc:
            raise ValueError(f"the script did not finish within {self.timeout:.0f} s") from exc
        except SubprocessFailed as exc:
            raise ValueError(f"Blender stopped ({exc.code}): {_tail(folder)}") from exc
        report = _report(folder)
        if not report.get("ok"):
            raise ValueError(str(report.get("error") or "the script stopped without a result")[:2000])
        model = folder / "model.glb"
        if problem := _glb_problem(model):
            raise ValueError(problem)
        check = validate_glb(model)
        triangles = int(check.metrics.get("glb_triangles", 0) or 0)
        if not check.passed:
            raise ValueError("; ".join(f"{c.name}: {c.detail}" for c in check.errors)[:1000])
        if triangles > self.budget:
            raise ValueError(f"{triangles} triangles, the limit is {self.budget}")
        size = _size(model)
        if not 0.002 <= max(size) <= 200:
            raise ValueError(f"the object is {max(size):.4f} m large; use metres and its real size")
        try:
            self._blender(folder, "render", "model.glb", str(RENDER_SIZE), str(RENDER_SAMPLES), *map(str, camera))
        except (SubprocessTimeout, SubprocessFailed) as exc:
            raise ValueError("the model could not be rendered") from exc
        notes = [str(n)[:200] for n in report.get("notes") or []][:10] if isinstance(report.get("notes"), list) else []
        facts = "; ".join([f"{triangles} triangles", f"{size[0]:.3f} m wide, {size[2]:.3f} m deep, {size[1]:.3f} m high", *notes])
        return Round(code, folder, triangles, size, facts, [_view(folder, name) for name in VIEWS], camera)


    def project(self, best: Round, picture: Path) -> bool:
        """The picture on the model, in place of the plain model. False when it has a background, or when anything goes wrong: then the plain one stays."""
        try:
            crop = llm_object.projection(picture.read_bytes())
            if crop is None:
                return False
            crop.save(best.folder / "picture.png")
            camera = [str(c) for c in best.camera]
            self._blender(best.folder, "texture", "model.glb", "picture.png", *camera)
            model = best.folder / "textured.glb"
            check = validate_glb(model) if not _glb_problem(model) else None
            if check is None or not check.passed or check.metrics.get("glb_triangles") != best.triangles:
                return False
            self._blender(best.folder, "render", "textured.glb", str(RENDER_SIZE), str(RENDER_SAMPLES), *camera)
            _view(best.folder, "three_quarter")
        except (OSError, ValueError, SubprocessTimeout, SubprocessFailed):
            return False
        model.replace(best.folder / "model.glb")
        return True


def _size(model: Path) -> tuple[float, float, float]:
    import trimesh

    lo, hi = trimesh.load(str(model), force="scene", process=False).bounds
    return tuple(round(float(b - a), 4) for a, b in zip(lo, hi, strict=True))  # type: ignore[return-value]


def _view(folder: Path, name: str) -> Path:
    """Blender writes the time of day into its PNGs. Saved again, the same model gives the same bytes, so the API's cache recognises it."""
    out = folder / f"{name}.png"
    try:
        with Image.open(folder / f"view_{name}.png") as image:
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
    shop = Workshop(workdir / "builds", blender, params.polygon_budget, max(1, threads), min(blender_timeout, 300.0))
    target = params.target_score if params.target_score is not None else 8.0
    corrections = params.max_iterations if params.max_iterations is not None else 3
    models: set[str] = set()
    refs = {"reference_ids": params.reference_ids, "polygon_budget": params.polygon_budget}

    def stage(name: str, status: str, **extra: Any) -> None:
        emit({"type": "stage", "name": name, "status": status, **extra})

    def log(message: str, level: str = "info") -> None:
        emit({"type": "log", "level": level, "message": message})

    def ask(task: str, **body: Any) -> dict:
        reply = ai({"task": task, **refs, **body})
        models.add(str(reply.get("model")))
        log(f"IA: {task} via {reply.get('provider')}/{reply.get('model')}{' (cache)' if reply.get('cached') else ''} tokens={reply.get('total_tokens', 0)}")
        return {**reply["data"], "outline": reply.get("outline_match") or 0.0} if isinstance(reply.get("data"), dict) else {}

    def build(answer: dict) -> Round:
        for attempt in range(1, REPAIRS + 1):
            code = str(answer.get("code") or "")
            try:
                return shop.build(code, _camera(answer))
            except ValueError as exc:
                error = str(exc)
                log(f"o script não montou (tentativa {attempt}): {error[:400]}", "warning")
            if attempt < REPAIRS:
                answer = ask("object_code", subject=params.subject or job["name"], error=error[:2000], code=code[:llm_object.MAX_CODE])
        raise PipelineError(f"the AI could not write a script that builds: {error[:600]}")

    stage("ai_code", "start")
    current = build(ask("object_code", subject=params.subject or job["name"]))
    stage("ai_code", "done", detail=f"{current.triangles} triângulos")

    stage("agent_loop", "start")
    rounds: list[Round] = []
    while True:
        review = ask("object_review", renders_b64=[base64.b64encode(v.read_bytes()).decode("ascii") for v in current.views], code=current.code, facts=current.facts)
        try:
            current.score = min(10.0, max(0.0, float(review.get("score") or 0)))
        except (TypeError, ValueError):
            current.score = 0.0
        current.issues = [str(i)[:300] for i in review.get("issues") or []][:12] if isinstance(review.get("issues"), list) else []
        current.outline = float(review.get("outline") or 0.0)
        rounds.append(current)
        log(f"rodada {len(rounds)}: nota {current.score:.1f}/10, contorno {current.outline:.0%}; {'; '.join(current.issues[:3])}")
        if current.score >= target or len(rounds) > corrections:
            break
        try:
            current = build(review)
        except QuotaWait:
            raise
        except PipelineError as exc:  # a correction that never builds does not spoil the rounds before it
            log(str(exc), "warning")
            break
    best = max(rounds, key=lambda r: (r.score, r.outline))
    picture = workdir / "picture.png"
    projected = picture.is_file() and shop.project(best, picture)
    log("a imagem foi projetada no modelo" if projected else "o modelo fica em cores lisas (a imagem não é um recorte)")
    stage("agent_loop", "done", detail=f"melhor nota {best.score:.1f}/10 em {len(rounds)} rodada(s)")
    return _deliver(job, params, workdir / "out", rounds, best, target, sorted(models), projected, stage)


def _deliver(job: dict, params: ObjectParams, out: Path, rounds: list[Round], best: Round, target: float, models: list[str], projected: bool,
             stage: Callable[..., None]) -> dict:
    stage("validate_outputs", "start")
    (out / "agent").mkdir(parents=True)
    shutil.copyfile(best.folder / "model.glb", out / "model.glb")
    shutil.copyfile(best.folder / "three_quarter.png", out / "thumbnail.png")
    (out / "agent" / "asset.py").write_text(best.code, encoding="utf-8")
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
    report = validate_glb(out / "model.glb")
    report.checks.append(ValidationCheck(name="likeness", status="pass" if best.score >= target else "warn",
                                         detail=f"the AI gives {best.score:.1f} of 10, the goal is {target:.1f}"))
    report.metrics.update(agent_best_score=best.score, agent_rounds=len(rounds), engine="blender")
    if not report.passed:
        raise PipelineError("output validation failed: " + "; ".join(f"{c.name}: {c.detail}" for c in report.errors))
    (out / "validation.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    stage("validate_outputs", "done")

    stage("package", "start")
    roles = {".glb": ("interchange", "glb"), ".png": ("preview", "png"), ".json": ("report", "json"), ".py": ("editable", "py")}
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