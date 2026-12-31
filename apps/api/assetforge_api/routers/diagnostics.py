"""Diagnostics for administrators: function check, recent log lines and verbose logging."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import __version__, diagnostics
from ..models import User
from ..security import get_db, require_admin
from ..services import audit

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


class ChecksIn(BaseModel):
    deep: bool = False


class VerboseIn(BaseModel):
    minutes: int = Field(ge=0, le=240)  # 0 = back to the configured level


@router.post("/checks", dependencies=[Depends(require_admin)])
def run_checks(body: ChecksIn, request: Request) -> dict[str, Any]:
    """Use every part of the server once; ``deep`` also asks the AI for two short answers."""
    return {"version": __version__, **diagnostics.run(request.app, deep=body.deep)}


@router.get("/logs", dependencies=[Depends(require_admin)])
def read_logs(request: Request, level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO", q: str = Query("", max_length=120),
              limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    """Latest log lines of this API process, newest first. Secrets are already removed."""
    return {**request.app.state.log_control.state(), "items": request.app.state.log_memory.read(level=level, text=q.strip(), limit=limit)}


@router.put("/logs/verbose")
def set_verbose(body: VerboseIn, request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Log everything for a number of minutes, then return to the configured level."""
    request.app.state.log_control.verbose(body.minutes)
    audit(db, admin.username, "diagnostics.verbose", "logs", "", request.client.host if request.client else "", minutes=body.minutes)
    db.commit()
    return request.app.state.log_control.state()
