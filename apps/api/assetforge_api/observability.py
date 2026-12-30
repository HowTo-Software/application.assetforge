"""One id per request: in the answer, in every log line it causes and in the error the person sees."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

from assetforge_contract import logs
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .db import utcnow

log = logging.getLogger("assetforge.http")

HEADER = b"x-request-id"
_VALID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
SLOW_S = 3.0
LONG_LIVED = ("/api/v1/events",)  # a stream stays open: its duration says nothing


class RequestLog:
    """Plain ASGI middleware (event streams and large downloads are not buffered). The query string is never logged: it can carry ``token=``."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        given = dict(scope["headers"]).get(HEADER, b"").decode("latin-1")
        rid = given if _VALID.match(given) else uuid.uuid4().hex[:16]
        token = logs.request_id.set(rid)
        started, status = time.monotonic(), 0

        async def answer(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message.get("headers", []), (HEADER, rid.encode())]}
            await send(message)

        try:
            await self.app(scope, receive, answer)
        except Exception:  # noqa: BLE001 - the last guard: the person gets an id that finds this traceback
            log.exception("unhandled error", extra={"method": scope["method"], "path": scope["path"]})
            if status:
                raise  # the answer had already started: only the server can close the connection
            body = json.dumps({"detail": "erro interno do servidor", "request_id": rid}).encode()
            await answer({"type": "http.response.start", "status": 500,
                          "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
        finally:
            self._log(scope, status, time.monotonic() - started)
            logs.request_id.reset(token)

    @staticmethod
    def _log(scope: Scope, status: int, seconds: float) -> None:
        path, method = scope["path"], scope["method"]
        worker = path.startswith("/api/v1/worker/")
        if status >= 500:
            level = logging.ERROR
        elif seconds > SLOW_S and path not in LONG_LIVED and not worker:
            level = logging.WARNING
        elif status >= 400 or (method not in ("GET", "HEAD") and not worker):
            level = logging.INFO
        else:
            level = logging.DEBUG  # page polling and worker heartbeats
        log.log(level, "request", extra={"method": method, "path": path, "http_status": status, "ms": round(seconds * 1000)})


class LogControl:
    """Verbose logging for a limited time, so a server is never left printing everything."""

    def __init__(self, level: str) -> None:
        self.configured = level
        self.until: datetime | None = None
        self._timer: threading.Timer | None = None
        self._guard = threading.Lock()

    def verbose(self, minutes: int) -> None:
        """``0`` returns to the configured level."""
        with self._guard:
            if self._timer:
                self._timer.cancel()
            self._timer = self.until = None
            logs.set_level("DEBUG" if minutes > 0 else self.configured)
            if minutes > 0:
                self.until = utcnow() + timedelta(minutes=minutes)
                self._timer = threading.Timer(minutes * 60, self.verbose, args=(0,))
                self._timer.daemon = True
                self._timer.start()

    def state(self) -> dict:
        return {"level": logs.current_level(), "configured": self.configured, "verbose_until": self.until.isoformat() if self.until else None}
