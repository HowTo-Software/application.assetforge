"""Chunked, resumable uploads of large files (archives of reference images, up to ``max_archive_gb``).

Why chunks: a single 5 GB request dies on any hiccup and many proxies cap the request body. The client slices the file in small byte ranges
(8 MiB by default), sends several in parallel, retries only the failed ones and can resume after a crash (``GET /uploads/{id}`` lists what the
server already has). The archive is NOT re-compressed or re-zipped: the byte ranges are written at their offset in one pre-sized file, so there
is no reassembly pass and the peak disk use is the file size itself. Each chunk carries an optional SHA-256 that the server verifies.

    POST   /uploads                      {filename, size, chunk_size?, sha256?}  -> id, chunk_size, total_chunks
    PUT    /uploads/{id}/chunks/{n}      raw bytes, header X-Chunk-SHA256 (optional)
    GET    /uploads/{id}                 status + received chunk indexes
    POST   /uploads/{id}/complete        checks every chunk, size and (if declared) the whole-file SHA-256
    DELETE /uploads/{id}                 abort and free the disk
"""

from __future__ import annotations

import hashlib
import re
import shutil
from datetime import timedelta
from pathlib import Path

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import UploadSession, User, new_id
from ..security import get_db, require_operator
from ..services import audit

router = APIRouter(prefix="/uploads", tags=["uploads"])
_ID = re.compile(r"^upl_[0-9a-f]{12}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
MIN_CHUNK = 64 * 1024
MIB = 1024 * 1024
GIB = 1024 * MIB


class UploadInit(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=1)
    chunk_size: int | None = Field(default=None, ge=MIN_CHUNK)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")


def upload_root(request: Request) -> Path:
    d = request.app.state.storage.root / "uploads"
    d.mkdir(exist_ok=True)
    return d


def session_dir(request: Request, upload_id: str) -> Path:
    if not _ID.match(upload_id):
        raise HTTPException(422, "invalid upload id")
    return upload_root(request) / upload_id


def data_path(request: Request, upload_id: str) -> Path:
    return session_dir(request, upload_id) / "data"


def received_chunks(directory: Path) -> list[int]:
    marks = directory / "received"
    return sorted(int(p.name) for p in marks.iterdir() if p.name.isdigit()) if marks.is_dir() else []


def expected_chunk_size(row: UploadSession, index: int) -> int:
    return row.chunk_size if index < row.total_chunks - 1 else row.size - (row.total_chunks - 1) * row.chunk_size


def get_session(db: Session, upload_id: str) -> UploadSession:
    row = db.get(UploadSession, upload_id) if _ID.match(upload_id) else None
    if row is None:
        raise HTTPException(404, "upload not found")
    return row


def public(row: UploadSession, received: list[int]) -> dict:
    return {"id": row.id, "filename": row.filename, "size": row.size, "chunk_size": row.chunk_size, "total_chunks": row.total_chunks,
            "status": row.status, "received": received, "received_count": len(received), "complete_ready": len(received) == row.total_chunks,
            "error": row.error or None}


def check_free_space(request: Request, extra_bytes: int) -> None:
    free = request.app.state.storage.free_bytes()[1]
    floor = int(request.app.state.settings.import_min_free_gb * GIB)
    if free - extra_bytes < floor:
        raise HTTPException(507, f"not enough free disk: {free // MIB} MiB free, {extra_bytes // MIB} MiB needed and {floor // MIB} MiB must stay free")


@router.post("", status_code=201)
def init_upload(body: UploadInit, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    s = request.app.state.settings
    if body.size > int(s.max_archive_gb * GIB):
        raise HTTPException(413, f"file larger than the {s.max_archive_gb:g} GB limit per archive; split it in several archives")
    chunk = body.chunk_size or s.upload_chunk_mb * MIB
    chunk = min(max(chunk, MIN_CHUNK), s.upload_max_chunk_mb * MIB)
    name = Path(body.filename.replace("\\", "/")).name.strip() or "upload.bin"
    check_free_space(request, body.size)
    row = UploadSession(id=new_id("upl_"), filename=name[:255], size=body.size, chunk_size=chunk, total_chunks=-(-body.size // chunk),
                        sha256=(body.sha256 or "").lower(), created_by=user.username)
    d = session_dir(request, row.id)
    (d / "received").mkdir(parents=True)
    with (d / "data").open("wb") as f:
        f.truncate(body.size)  # sparse where the filesystem supports it; chunks are written at their offset
    db.add(row)
    audit(db, user.username, "upload.create", "upload", row.id, filename=row.filename, size=row.size)
    db.commit()
    return public(row, []) | {"max_parallel": 6}


@router.get("/{upload_id}")
def get_upload(upload_id: str, request: Request, _: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    row = get_session(db, upload_id)
    return public(row, received_chunks(session_dir(request, upload_id)))


@router.put("/{upload_id}/chunks/{index}")
async def put_chunk(upload_id: str, index: int, request: Request, x_chunk_sha256: str | None = Header(default=None),
                    _: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    row = get_session(db, upload_id)
    if row.status != "uploading":
        raise HTTPException(409, f"upload is {row.status}")
    if not 0 <= index < row.total_chunks:
        raise HTTPException(422, f"chunk index must be 0..{row.total_chunks - 1}")
    want = expected_chunk_size(row, index)
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) != want:
        raise HTTPException(422, f"chunk {index} must be exactly {want} bytes")
    digest = hashlib.sha256()
    written = 0
    path = data_path(request, upload_id)
    if not path.is_file():
        raise HTTPException(410, "upload data is gone (expired or aborted)")
    offset = index * row.chunk_size
    with path.open("r+b") as f:
        f.seek(offset)
        async for part in request.stream():
            written += len(part)
            if written > want:
                raise HTTPException(422, f"chunk {index} must be exactly {want} bytes")
            digest.update(part)
            await anyio.to_thread.run_sync(f.write, part)
    if written != want:
        raise HTTPException(422, f"chunk {index} must be exactly {want} bytes (got {written})")
    if x_chunk_sha256 and not hmac_equal(x_chunk_sha256.lower(), digest.hexdigest()):
        raise HTTPException(422, f"chunk {index} SHA-256 mismatch; send it again")
    mark = session_dir(request, upload_id) / "received" / str(index)
    mark.write_text(digest.hexdigest())
    row.updated_at = utcnow()
    db.commit()
    return {"index": index, "sha256": digest.hexdigest(), "received_count": len(received_chunks(session_dir(request, upload_id))), "total_chunks": row.total_chunks}


def hmac_equal(a: str, b: str) -> bool:
    import hmac

    return hmac.compare_digest(a, b)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(4 * MIB):
            h.update(block)
    return h.hexdigest()


@router.post("/{upload_id}/complete")
async def complete_upload(upload_id: str, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    row = get_session(db, upload_id)
    if row.status == "complete":
        return public(row, list(range(row.total_chunks)))
    if row.status != "uploading":
        raise HTTPException(409, f"upload is {row.status}")
    directory = session_dir(request, upload_id)
    got = received_chunks(directory)
    missing = sorted(set(range(row.total_chunks)) - set(got))
    if missing:
        raise HTTPException(409, {"message": f"{len(missing)} chunk(s) missing", "missing": missing[:200]})
    path = data_path(request, upload_id)
    if path.stat().st_size != row.size:
        raise HTTPException(409, "stored size differs from the declared size")
    digest = None
    if row.sha256:  # the whole-file hash costs one sequential read; it is only paid when the client asked for the check
        digest = await anyio.to_thread.run_sync(_file_sha256, path)
        if digest != row.sha256:
            raise HTTPException(422, "whole-file SHA-256 mismatch: the archive is corrupted; upload it again")
    row.status = "complete"
    row.updated_at = utcnow()
    audit(db, user.username, "upload.complete", "upload", row.id, size=row.size)
    db.commit()
    return public(row, got) | {"sha256": digest}


@router.delete("/{upload_id}")
def abort_upload(upload_id: str, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)) -> dict:
    row = get_session(db, upload_id)
    from ..models import Shipment

    if db.scalar(select(Shipment.id).where(Shipment.upload_id == row.id, Shipment.status.in_(("extracting", "analyzing")))):
        raise HTTPException(409, "the archive is being processed")
    shutil.rmtree(session_dir(request, upload_id), ignore_errors=True)
    row.status = "aborted"
    audit(db, user.username, "upload.abort", "upload", row.id)
    db.commit()
    return {"id": row.id, "status": "aborted"}


def prune_uploads(app) -> int:
    """Delete upload sessions that never completed and went stale (called periodically). Returns how many were removed."""
    s = app.state.settings
    cutoff = utcnow() - timedelta(hours=s.upload_session_hours)
    removed = 0
    with app.state.db.session() as db:
        for row in db.scalars(select(UploadSession).where(UploadSession.status == "uploading", UploadSession.updated_at < cutoff)):
            shutil.rmtree(app.state.storage.root / "uploads" / row.id, ignore_errors=True)
            row.status, row.error = "aborted", "expired"
            removed += 1
        db.commit()
    return removed
