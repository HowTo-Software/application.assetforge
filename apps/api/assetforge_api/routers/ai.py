"""The HTS AI Gateway connection as people see it, and the worker proxy.

Workers never see the gateway key: they call ``POST /worker/jobs/{id}/ai`` with their lease, the API builds the prompt from versioned
templates, asks the gateway and returns the validated JSON. The API never executes what the model returns; only the Blender scripts of
``agent.object`` jobs are run at all, by the worker and in its sandbox.
"""

from __future__ import annotations

import base64
import binascii
from datetime import timedelta
from functools import partial
from typing import Any, Literal

from anyio import CapacityLimiter, to_thread
from assetforge_vision import llm_object, llm_spec
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import memory
from ..ai import answers, gateway
from ..db import utcnow
from ..models import AiRequest, User, Worker
from ..security import current_worker, get_db, require_admin, require_viewer
from ..services import audit
from .references import reference_path
from .workers import _lease_job

router = APIRouter(prefix="/ai", tags=["ai"])
worker_router = APIRouter(prefix="/worker", tags=["worker-protocol"])
MAX_IMAGES = 10
AI_CALLS = CapacityLimiter(32)  # threads of their own: answers take minutes, and heartbeats must not wait for them
OBJECT_TIMEOUT_S = 900.0  # a script is thousands of tokens: a local model needs minutes for it
TASKS = {"agent.building": {"spec", "critique"}, "agent.object": {"object_code", "object_review"}}  # what each job type may ask


class SettingsIn(BaseModel):
    agent_iterations: int | None = Field(default=None, ge=0, le=5)
    target_score: float | None = Field(default=None, ge=0, le=10)


@router.get("/status")
def status(request: Request, user: User = Depends(require_viewer), db: Session = Depends(get_db)) -> dict:
    """Is the gateway connected and does it offer AssetForge's models? Its address is only shown to administrators."""
    settings = request.app.state.settings
    out = {**gateway.status(settings), **answers.get_ai_settings(db), "memory_enabled": memory.enabled(settings)}
    return {**out, "url": settings.llm_gateway_url.strip()} if user.role == "admin" and out["configured"] else out


@router.get("/models", dependencies=[Depends(require_viewer)])
def list_models(request: Request) -> dict:
    """Chat models the AssetForge key may call."""
    settings = request.app.state.settings
    try:
        items = gateway.models(settings)
    except gateway.GatewayError as exc:
        return {"items": [], "reason": str(exc)}
    uses = {settings.llm_gateway_text_model: "text", settings.llm_gateway_vision_model: "vision"}
    return {"items": [{**m, "use": uses.get(m["model"])} for m in items], "reason": None}


@router.post("/test", dependencies=[Depends(require_admin)])
def test_connection(request: Request, db: Session = Depends(get_db)) -> dict:
    """Ask the text model for one word (spends a few tokens)."""
    settings = request.app.state.settings
    model = settings.llm_gateway_text_model
    try:
        reply = gateway.chat(settings, "", "Reply with the single word: ready", max_tokens=50)
    except gateway.GatewayError as exc:
        if gateway.configured(settings):
            answers.record_failure(db, exc, model=model, task="test")
        return {"ok": False, "error": str(exc)}
    answers.record(db, model=model, task="test", status="ok", reply=reply)
    return {"ok": True, "model": reply.model, "seconds": reply.seconds}


@router.get("/settings", dependencies=[Depends(require_viewer)])
def read_settings(db: Session = Depends(get_db)) -> dict:
    return answers.get_ai_settings(db)


@router.put("/settings")
def write_settings(body: SettingsIn, request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    values = body.model_dump(exclude_none=True)
    audit(db, admin.username, "ai.settings", "ai", "", request.client.host if request.client else "", **values)
    return answers.put_ai_settings(db, values)


@router.get("/usage", dependencies=[Depends(require_viewer)])
def usage(db: Session = Depends(get_db)) -> dict:
    """AssetForge's own requests and tokens, today (UTC) and in the last 7 days. Spending and limits are on the gateway."""
    now = utcnow()

    def total(since) -> dict[str, int]:  # noqa: ANN001
        n, tokens = db.execute(select(func.count(AiRequest.id), func.coalesce(func.sum(AiRequest.total_tokens), 0))
                               .where(AiRequest.ts >= since, AiRequest.status == "ok")).one()
        return {"requests": int(n), "tokens": int(tokens)}

    week = now - timedelta(days=7)
    failed = db.scalar(select(func.count(AiRequest.id)).where(AiRequest.ts >= week, AiRequest.status.in_(("error", "quota", "auth"))))
    return {"today": total(answers.day_start(now)), "week": {**total(week), "failed": int(failed or 0)}}


@router.get("/requests", dependencies=[Depends(require_viewer)])
def history(limit: int = 50, job_id: str = "", db: Session = Depends(get_db)) -> list[dict]:
    q = select(AiRequest).order_by(AiRequest.id.desc()).limit(max(1, min(limit, 500)))
    if job_id:
        q = q.where(AiRequest.job_id == job_id)
    return [{"id": x.id, "ts": x.ts.isoformat(), "provider": x.provider, "model": x.model, "task": x.task, "job_id": x.job_id, "status": x.status,
             "prompt_tokens": x.prompt_tokens, "output_tokens": x.output_tokens, "total_tokens": x.total_tokens, "latency_ms": x.latency_ms,
             "error": x.error} for x in db.execute(q).scalars()]


# ============================================================================================ worker proxy
class WorkerAiIn(BaseModel):
    lease_token: str
    task: Literal["spec", "critique", "object_code", "object_review"]
    reference_ids: list[str] = Field(min_length=1, max_length=4)
    renders_b64: list[str] = Field(default_factory=list, max_length=6)  # PNG/JPEG renders of the current model (critique)
    category_hint: str = Field(default="", max_length=40)
    validation_error: str = Field(default="", max_length=2000)
    previous: dict | None = None
    spec: dict | None = None
    iteration: int = Field(default=0, ge=0, le=20)
    subject: str = Field(default="", max_length=200)
    polygon_budget: int = Field(default=10_000, ge=200, le=2_000_000)
    code: str = Field(default="", max_length=llm_object.MAX_CODE)
    error: str = Field(default="", max_length=2000)
    facts: str = Field(default="", max_length=3000)


def decode_image(b64: str, limit: int) -> tuple[bytes, str]:
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "invalid base64 image") from exc
    if len(data) > limit:
        raise HTTPException(413, "render image too large")
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data, "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return data, "image/jpeg"
    raise HTTPException(422, "renders must be PNG or JPEG")


def _object_question(body: WorkerAiIn, refs: list[bytes], settings) -> tuple[list[tuple[bytes, str]], str, dict, float | None]:  # noqa: ANN001
    """Pictures, prompt, schema and outline match of an ``agent.object`` question. What can be measured in the pictures is measured here, not guessed by the AI."""
    renders = [decode_image(b, settings.max_reference_mb * 1024 * 1024)[0] for b in body.renders_b64]
    try:
        measured, match = llm_object.measure(refs[0]), None
        if body.task == "object_code":
            prompt, schema = llm_object.code_prompt(len(refs), body.polygon_budget, measured, body.subject, body.error, body.code), llm_object.CODE_SCHEMA
        else:
            if not renders or not body.code:
                raise HTTPException(422, "object_review needs renders_b64 and code")
            match = llm_object.outline_match(refs[0], renders[0])
            comparison = "" if match is None else f"outline overlap with the reference: {match:.0%}\n{llm_object.measure(renders[0])}"
            prompt = llm_object.review_prompt(len(refs), len(renders), body.polygon_budget, body.code, body.facts, measured, comparison)
            schema = llm_object.REVIEW_SCHEMA
        return [(llm_object.flatten(data), "image/jpeg") for data in (*refs, *renders)], prompt, schema, match
    except (OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "a picture could not be read") from exc


@worker_router.post("/jobs/{job_id}/ai")
async def worker_ai(job_id: str, body: WorkerAiIn, request: Request, worker: Worker = Depends(current_worker), db: Session = Depends(get_db)) -> Any:
    job = _lease_job(db, job_id, worker, body.lease_token)
    if body.task not in TASKS.get(job.job_type, set()):
        raise HTTPException(403, "this job type may not ask the AI for this")
    if body.task.startswith("object_") and set(body.reference_ids) - set(job.params["reference_ids"]):
        raise HTTPException(403, "these pictures do not belong to the job")
    settings = request.app.state.settings
    refs = [(reference_path(request, r).read_bytes(), "image/png") for r in body.reference_ids]
    system, version, how, match = llm_spec.SYSTEM, llm_spec.PROMPT_VERSION, {}, None
    if body.task.startswith("object_"):
        # answers are remembered per job: an interrupted one continues where it was, a new one is a new try
        system, version, how = llm_object.SYSTEM, f"{llm_object.PROMPT_VERSION}:{job_id}", {
            "max_tokens": llm_object.MAX_ANSWER, "reasoning_effort": llm_object.REASONING, "timeout_s": OBJECT_TIMEOUT_S}
        images, prompt, schema, match = await run_in_threadpool(_object_question, body, [data for data, _ in refs], settings)
    elif body.task == "spec":
        images = refs
        prompt = llm_spec.spec_prompt(len(refs), body.category_hint, body.validation_error, body.previous)
        schema = llm_spec.SPEC_SCHEMA
    else:
        if not body.renders_b64 or body.spec is None:
            raise HTTPException(422, "critique needs renders_b64 and spec")
        renders = [decode_image(b, settings.max_reference_mb * 1024 * 1024) for b in body.renders_b64]
        images = refs + renders
        prompt = llm_spec.critique_prompt(len(refs), len(renders), body.spec, body.iteration)
        schema = llm_spec.CRITIQUE_SCHEMA
    if len(images) > MAX_IMAGES:
        raise HTTPException(422, "too many images")
    try:
        ans = await to_thread.run_sync(partial(answers.generate_json, db, settings, body.task, system, prompt, images, schema, version, job_id, **how),
                                       limiter=AI_CALLS)
    except answers.AiRejected as exc:
        raise HTTPException(502, f"a IA recusou o pedido: {str(exc)[:600]}") from exc
    except answers.AiUnavailable as exc:  # the worker waits, or hands the job back without using an attempt
        wait = max(5.0, (exc.retry_at - utcnow()).total_seconds()) if exc.retry_at else None
        return JSONResponse(status_code=429, content={"detail": str(exc)[:1500], "retry_after_s": wait})
    return {"data": ans.data, "provider": ans.provider, "model": ans.model, "cached": ans.cached, "total_tokens": ans.total_tokens, "outline_match": match}
