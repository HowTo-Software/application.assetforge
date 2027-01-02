"""Structured answers from the gateway, with a cache and a history of every call.

Answers are cached by (task, prompt version, model, schema, images, prompt), so repeating a job costs nothing. Keys, budgets, rate limits and
fallbacks belong to the gateway: when it says "not now", callers get :class:`AiUnavailable` with the moment to try again.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import AiCache, AiRequest, Setting
from . import gateway

DEFAULT_SETTINGS = {"agent_iterations": 3, "target_score": 8.0}
# How long a caller should wait after each kind of failure, when the gateway does not say
WAIT_S = {"quota": 60.0, "auth": 600.0, "error": 30.0}


class AiRejected(Exception):
    """The gateway rejected the request itself; repeating it does not help."""


class AiUnavailable(Exception):
    def __init__(self, message: str, retry_at: datetime | None = None) -> None:
        super().__init__(message)
        self.retry_at = retry_at


@dataclass
class AiAnswer:
    data: Any
    model: str
    cached: bool
    total_tokens: int = 0
    provider: str = gateway.PROVIDER


def get_ai_settings(db: Session) -> dict[str, Any]:
    row = db.get(Setting, "ai")
    stored = row.value if row else {}
    return {k: stored.get(k, v) for k, v in DEFAULT_SETTINGS.items()}  # settings of removed features are ignored


def put_ai_settings(db: Session, values: dict[str, Any]) -> dict[str, Any]:
    current = {**get_ai_settings(db), **{k: v for k, v in values.items() if k in DEFAULT_SETTINGS}}
    row = db.get(Setting, "ai")
    if row is None:
        db.add(Setting(key="ai", value=current))
    else:
        row.value = current
    db.commit()
    return current


def day_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def next_day(now: datetime) -> datetime:
    """When a spent daily budget is worth another try."""
    return day_start(now) + timedelta(days=1, minutes=1)


def cache_key(task: str, prompt_version: str, model: str, schema: dict, images: list[tuple[bytes, str]], prompt: str) -> str:
    h = hashlib.sha256()
    for part in (task, prompt_version, model, json.dumps(schema, sort_keys=True), prompt):
        h.update(part.encode())
        h.update(b"\0")
    for data, mime in images:
        h.update(hashlib.sha256(data).digest())
        h.update(mime.encode())
    return h.hexdigest()


def record(db: Session, *, model: str, task: str, status: str, job_id: str = "", reply: gateway.Reply | None = None, error: str = "") -> None:
    db.add(AiRequest(provider=gateway.PROVIDER, model=model, task=task, job_id=job_id, status=status, error=error[:400],
                     prompt_tokens=reply.prompt_tokens if reply else 0, output_tokens=reply.completion_tokens if reply else 0,
                     total_tokens=reply.total_tokens if reply else 0, latency_ms=int(reply.seconds * 1000) if reply else 0))
    db.commit()


def record_failure(db: Session, exc: gateway.GatewayError, *, model: str, task: str, job_id: str = "") -> None:
    record(db, model=model, task=task, job_id=job_id, status=exc.kind if exc.kind in ("quota", "auth") else "error", error=str(exc))


def _retry_at(exc: gateway.GatewayError, now: datetime) -> datetime | None:
    if isinstance(exc, gateway.QuotaError) and exc.budget:
        return next_day(now)
    wait = exc.retry_after_s or WAIT_S.get(exc.kind)
    return now + timedelta(seconds=max(wait, 5.0)) if wait else None


def generate_json(db: Session, settings, task: str, system: str, prompt: str, images: list[tuple[bytes, str]], schema: dict, prompt_version: str,
                  job_id: str = "", **how: Any) -> AiAnswer:
    """``how`` (``max_tokens``, ``reasoning_effort``, ``timeout_s``) changes how long the model takes, not what was asked: it is not part of the cache key."""
    model = settings.llm_gateway_vision_model
    key = cache_key(task, prompt_version, model, schema, images, prompt)
    if (hit := db.get(AiCache, key)) is not None:
        hit.hits += 1
        record(db, model=model, task=task, job_id=job_id, status="cache")
        return AiAnswer(hit.response.get("data"), model, True)
    db.commit()  # the model may take minutes: give the database connection back meanwhile
    try:
        data, reply = gateway.chat_json(settings, system, prompt, images, schema, model=model, **how)
    except gateway.NotConfigured as exc:
        raise AiUnavailable(str(exc)) from exc
    except gateway.GatewayError as exc:
        record_failure(db, exc, model=model, task=task, job_id=job_id)
        if isinstance(exc, (gateway.RequestRejected, gateway.TooLong)):
            raise AiRejected(str(exc)) from exc
        raise AiUnavailable(str(exc), _retry_at(exc, utcnow())) from exc
    record(db, model=model, task=task, job_id=job_id, status="ok", reply=reply)
    if db.get(AiCache, key) is None:  # an identical request may have finished meanwhile
        db.add(AiCache(key=key, model=model, task=task, prompt_version=prompt_version, response={"data": data}))
        db.commit()
    return AiAnswer(data, model, False, reply.total_tokens)
