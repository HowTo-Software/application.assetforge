"""Reading images: what an object is, and the description of a house.

The model only fills the fields of strict schemas; nothing it writes is executed, and an answer that does not validate is reported as invalid.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
import uuid
from typing import Any

from assetforge_vision.identify import SYSTEM_IDENTIFY, USER_IDENTIFY, parse_identification, tier_of
from assetforge_vision.kits import route
from assetforge_vision.mapper import pick_base
from assetforge_vision.prompt import SYSTEM, USER_ANALYSIS
from assetforge_vision.schema import DescriptionError, HouseDescription, extract_json, parse_analysis
from fastapi import HTTPException

from . import gateway

log = logging.getLogger("assetforge.vision")

BASE_LABELS = {
    "ref01": "Térrea com varanda (craftsman)", "ref02": "Sobrado de quatro águas", "ref03": "Meios níveis (tijolo + tábuas)",
    "ref04": "Moderna de telhado inclinado", "ref05": "Sobrado de tijolo", "ref06": "Sobrado com varanda e garagem", "bungalow": "Bangalô moderno",
}
CATEGORY_FROM_VLM = {"house": "building", "vehicle": "vehicle", "character": "npc", "tree": "prop", "prop": "prop"}
_PROMPTS = {"identify": (SYSTEM_IDENTIFY, USER_IDENTIFY, 900), "analysis": (SYSTEM, USER_ANALYSIS, 1400)}
JOB_KEEP_S = 3600


def ask(settings, png: bytes, task: str, timeout_s: float | None = None, model: str | None = None) -> gateway.Reply:
    """``model``: one our key lists (None = the ``assetforge-vision`` alias)."""
    system, prompt, max_tokens = _PROMPTS[task]
    return gateway.chat(settings, system, prompt, [png], model=model, max_tokens=max_tokens, timeout_s=timeout_s)


def check_model(settings, model: str | None) -> None:
    """422 when the chosen model is not one our key lists (when the gateway cannot be asked, the reading itself will say why)."""
    if not model:
        return
    try:
        names = {m["model"] for m in gateway.models(settings)}
    except gateway.GatewayError:
        return
    if model not in names:
        raise HTTPException(422, f"the AssetForge key does not offer the model {model!r} on the {gateway.NAME}")


def describe(answer: str, image_size: tuple[int, int] | None = None) -> dict[str, Any]:
    """Validate a raw ``analysis`` answer."""
    try:
        raw = extract_json(answer)
        analysis = parse_analysis(raw)
        out: dict[str, Any] = {"valid": True, "category": analysis.category, "subject": analysis.subject, "isolated_object": analysis.isolated_object,
                               "route": route(analysis, image_size)}
        if analysis.house is not None:
            given = raw["house"] if isinstance(raw.get("house"), dict) else raw
            base = pick_base(analysis.house)
            out.update(description=analysis.house.to_dict(), base=base, base_label=BASE_LABELS.get(base, base),
                       fields_missing=[k for k in HouseDescription().to_dict() if k not in given])
        return out
    except DescriptionError as exc:
        return {"valid": False, "error": str(exc)}


def identify(settings, png: bytes, size: tuple[int, int] | None, timeout_s: int = 900, model: str | None = None) -> dict[str, Any]:
    """Name the object with open vocabulary first; when the answer does not fit that format, fall back to the closed-list reading."""
    reply = ask(settings, png, "identify", timeout_s, model)
    try:
        return {"valid": True, "open": True, **parse_identification(reply.text).to_dict(), "model": reply.model}
    except DescriptionError as exc:
        log.debug("open identification did not validate; asking for the closed list", extra={"model": reply.model, "err": str(exc)})
    reply = ask(settings, png, "analysis", timeout_s, model)
    out = {**describe(reply.text, size), "model": reply.model}
    if out["valid"]:
        out.update(open=False, kind=out["category"], tier=CATEGORY_FROM_VLM.get(out["category"], "") or tier_of("", out["subject"] or ""))
    return out


def identify_with_retry(settings, png: bytes, size: tuple[int, int] | None, attempts: int = 2, model: str | None = None) -> dict[str, Any]:
    """One extra attempt when the model answers something that fails the strict schema (valid JSON is not guaranteed)."""
    result: dict[str, Any] = {}
    for _ in range(attempts):
        result = identify(settings, png, size, model=model)
        if result.get("valid"):
            break
    return result


class VisionJobs:
    """House descriptions running in the background. In memory: a restart forgets them and the dashboard asks again."""

    def __init__(self) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def submit(self, settings, png: bytes, size: tuple[int, int]) -> str:
        jid = f"vis_{uuid.uuid4().hex[:12]}"
        with self._lock:
            for old in [k for k, j in self._jobs.items() if j["finished"] and time.time() - j["finished"] > JOB_KEEP_S]:
                del self._jobs[old]
            self._jobs[jid] = {"id": jid, "status": "queued", "started": None, "finished": None, "error": None}
        context = contextvars.copy_context()  # the lines of the thread keep the id of the request
        threading.Thread(target=context.run, args=(self._run, self._jobs[jid], settings, png, size), daemon=True, name=jid).start()
        return jid

    @staticmethod
    def _run(job: dict[str, Any], settings, png: bytes, size: tuple[int, int]) -> None:
        job.update(status="running", started=time.time())
        try:
            reply = ask(settings, png, "analysis")
            done = {"status": "succeeded", "seconds": reply.seconds, "new_tokens": reply.completion_tokens, "raw_answer": reply.text, **describe(reply.text, size)}
        except gateway.GatewayError as exc:
            done = {"status": "failed", "error": str(exc)[:300]}
        except Exception as exc:  # noqa: BLE001 - a background thread must never die silently
            log.exception("vision analysis crashed", extra={"analysis": job["id"]})
            done = {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        job.update({"finished": time.time(), **done})

    def get(self, jid: str) -> dict[str, Any] | None:
        job = self._jobs.get(jid)
        return dict(job) if job else None
