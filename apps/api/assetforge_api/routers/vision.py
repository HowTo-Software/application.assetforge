"""Image -> house description with the vision model of the HTS AI Gateway. The reading itself is in ``ai/vision.py``."""

from __future__ import annotations

import logging
import re
from typing import Any

from assetforge_vision.mapper import description_to_spec, pick_base
from assetforge_vision.schema import DescriptionError, parse_description
from fastapi import APIRouter, Depends, HTTPException, Request
from PIL import Image
from pydantic import BaseModel, Field

from ..ai import gateway, vision
from ..models import User
from ..security import require_operator, require_viewer
from .references import reference_path

log = logging.getLogger("assetforge.vision")
router = APIRouter(prefix="/vision", tags=["vision"])


class DescribeIn(BaseModel):
    reference_id: str = Field(pattern=r"^ref_[0-9a-f]{12}$")


class PreviewIn(BaseModel):
    description: dict[str, Any]
    seed: int = Field(default=1, ge=0, le=2**31 - 1)


@router.get("/status", dependencies=[Depends(require_viewer)])
def status(request: Request) -> dict[str, Any]:
    """Can images be read right now?"""
    s = gateway.status(request.app.state.settings)
    return {"enabled": s["configured"], "ready": s["ready"], "model": s.get("vision_model"), "reason": s["reason"]}


@router.post("/describe", status_code=202)
def describe(body: DescribeIn, request: Request, user: User = Depends(require_operator)) -> dict[str, Any]:
    settings = request.app.state.settings
    state = gateway.status(settings)
    if not state["ready"]:
        raise HTTPException(503, state["reason"])
    path = reference_path(request, body.reference_id)
    with Image.open(path) as im:
        size = im.size
    jid = request.app.state.vision_jobs.submit(settings, path.read_bytes(), size)
    log.info("vision analysis started", extra={"analysis": jid, "user": user.username, "reference": body.reference_id})
    return {"id": jid, "status": "queued"}


@router.get("/describe/{job_id}", dependencies=[Depends(require_viewer)])
def describe_status(job_id: str, request: Request) -> dict[str, Any]:
    if not re.fullmatch(r"vis_[0-9a-f]{12}", job_id):
        raise HTTPException(422, "invalid analysis id")
    job = request.app.state.vision_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "analysis not found (the API may have restarted)")
    return job


@router.post("/preview", dependencies=[Depends(require_viewer)])
def preview(body: PreviewIn) -> dict[str, Any]:
    """Validate an (edited) description and say which kit house it will be built on."""
    try:
        desc = parse_description(body.description)
        spec = description_to_spec(desc, body.seed)
    except (DescriptionError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    base = pick_base(desc)
    return {"valid": True, "description": desc.to_dict(), "base": base, "base_label": vision.BASE_LABELS.get(base, base), "wings": len(spec.wings),
            "features": [f.type for f in spec.features]}
