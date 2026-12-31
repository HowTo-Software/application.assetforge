"""Logging shared by the API and the workers, with the conventions of the other HTS AI services.

One line per event, as text or JSON, always with the fields passed in ``extra=`` and the id of the request being served. Secrets are removed
before a line leaves the process: tokens travel in some URLs (``?token=``) and errors can quote headers.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from collections import deque
from contextvars import ContextVar
from typing import Any

request_id: ContextVar[str] = ContextVar("assetforge_request_id", default="")

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
NOISY = ("httpx", "httpcore", "multipart", "python_multipart", "PIL", "trimesh", "asyncio")
_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}
_SENSITIVE_KEY = re.compile(r"secret|passw|authorization|api[_-]?key|cookie|credential|(?:^|_)token$", re.I)
# name=value and name: value, also inside JSON, a printed dict or JSON quoted again (\"name\": \"value\"). A cut value has no closing quote.
# In JSON quoted again, with n backslashes at the opening quote: n close it, each backslash that ends the value adds 2n + 2, and a quote inside
# the value has 2n + 1.
_NAME = r"\b[a-z0-9_-]{0,40}(?:password|passwd|pwd|secret(?:[_-]?key)?|token|api[_-]?key|authorization)"
_QUOTE = r"""\\*["']"""
_VALUE = r"""(?P<bs>\\+)(?P<q>["']).*?(?:(?<!\\)(?:(?P=bs)\\(?P=bs)\\)*(?P=bs)(?P=q)|$)|"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?|(?:(?:basic|bearer|digest)\s+)?[^\s&,;]+"""
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+"), "Bearer [redacted]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*"), "[redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), "[redacted]"),
    (re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+@"), "[redacted]@"),
    (re.compile(rf"(?i)({_NAME}{_QUOTE}?\s*[=:]\s*)(?:{_VALUE})", re.S), r"\1[redacted]"),
]


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def fields_of(record: logging.LogRecord) -> dict[str, Any]:
    """The ``extra=`` values of a record, safe to print."""
    out: dict[str, Any] = {}
    for key, value in record.__dict__.items():
        if key in _RESERVED or key.startswith("_"):
            continue
        if _SENSITIVE_KEY.search(key):
            out[key] = "[redacted]"
        elif isinstance(value, bool | int | float) or value is None:
            out[key] = value
        else:
            out[key] = redact(str(value))[:1000]
    return out


def entry_of(record: logging.LogRecord) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
        "level": record.levelname, "logger": record.name, "msg": redact(record.getMessage())}
    if rid := request_id.get():
        entry["request_id"] = rid
    if extra := fields_of(record):
        entry["fields"] = extra
    if record.exc_info:
        entry["exc"] = redact(logging.Formatter().formatException(record.exc_info))[-8000:]
    return entry


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = entry_of(record)
        return json.dumps({"service": self.service, **entry, **entry.pop("fields", {})}, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        e = entry_of(record)
        line = f"{e['ts']} {e['level']} [{e['logger']}] {e['msg']}"
        values = {**({"request_id": e["request_id"]} if "request_id" in e else {}), **e.get("fields", {})}
        if values:
            line += " " + " ".join(f"{k}={v}" for k, v in values.items())
        return line + (f"\n{e['exc']}" if "exc" in e else "")


class _Stdout(logging.StreamHandler):
    """Writes to whatever ``sys.stdout`` is now, so a replaced stream (tests, services) is followed."""

    def __init__(self) -> None:
        logging.Handler.__init__(self)

    @property
    def stream(self):  # noqa: ANN201
        return sys.stdout


class LogMemory(logging.Handler):
    """The latest lines, for the Diagnostics page. Bounded; lost on restart (the container log keeps everything)."""

    def __init__(self, size: int = 2000) -> None:
        super().__init__()
        self._entries: deque[dict[str, Any]] = deque(maxlen=size)
        self._next = 1
        self._guard = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = entry_of(record)
            with self._guard:
                self._entries.append({"id": self._next, **entry})
                self._next += 1
        except Exception:  # noqa: BLE001 - logging must never break the caller
            self.handleError(record)

    def read(self, *, level: str = "DEBUG", text: str = "", after: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        """Newest first."""
        wanted, needle = logging.getLevelName(level), text.lower()
        with self._guard:
            entries = list(self._entries)
        out = []
        for e in reversed(entries):
            if e["id"] <= after or len(out) >= limit:
                break
            if logging.getLevelName(e["level"]) >= wanted and (not needle or needle in json.dumps(e, ensure_ascii=False).lower()):
                out.append(e)
        return out


def setup_logging(service: str, level: str = "INFO", as_json: bool = False, memory: LogMemory | None = None) -> None:
    """Install the handlers on the root logger. Safe to repeat: only handlers installed by this function are replaced."""
    root = logging.getLogger()
    for old in [h for h in root.handlers if isinstance(h, _Stdout | LogMemory)]:
        root.removeHandler(old)
    out = _Stdout()
    out.setFormatter(JsonFormatter(service) if as_json else TextFormatter())
    root.addHandler(out)
    if memory is not None:
        root.addHandler(memory)
    set_level(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):  # same format for the web server's own lines
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)  # it prints ``?token=``; the API logs each request itself


def set_level(level: str) -> None:
    """Verbose (``DEBUG``) applies to AssetForge's own loggers; libraries stay at INFO, and the chatty ones at WARNING."""
    level = level.upper()
    if level not in LEVELS:
        raise ValueError(f"log level must be one of {', '.join(LEVELS)}")
    logging.getLogger().setLevel("INFO" if level == "DEBUG" else level)
    logging.getLogger("assetforge").setLevel(level)
    for name in NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)


def current_level() -> str:
    return logging.getLevelName(logging.getLogger("assetforge").getEffectiveLevel())
