"""What a log line shows, and what it must never show."""

import json
import logging

import pytest
from assetforge_contract import logs


def _record(message: str, *args, **extra) -> logging.LogRecord:
    return logging.getLogger("assetforge.test").makeRecord("assetforge.test", logging.WARNING, __file__, 1, message, args, None, extra=extra)


@pytest.mark.parametrize("text", [
    "GET /events?token=eyJhbGciOiJI.eyJzdWIiOiJh.c2lnbmF0dXJl&x=1", "Authorization: Bearer abcdef123456", "mssql+pyodbc://sa:SuperSecret1@db/x",
    'password="SuperSecret1"', "key sk-assetforge-SuperSecret1",
    '{"password":"SuperSecret1"}', "{'password': 'SuperSecret1'}", r'{"password": "a\"SuperSecret1"}', r'body "{\"client_secret\": \"SuperSecret1\"}"',
    '{"access_token": "SuperSecret1 cut he', "Authorization: Basic SuperSecret1==", "SECRET_KEY=SuperSecret1",
])
def test_secrets_are_removed(text):
    clean = logs.redact(text)
    assert "redacted" in clean and not any(s in clean for s in ("SuperSecret1", "abcdef123456", "eyJzdWIi"))


@pytest.mark.parametrize("times_quoted", [1, 2, 3, 4])
@pytest.mark.parametrize("secret", ["PART1-PART2", 'PART1"PART2', "PART1'PART2", 'PART1\\"PART2', 'PART1", "x": "PART2', "PART1\\PART2\\", "PART1 PART2, PART3"])
def test_no_part_of_a_secret_is_left_however_often_it_was_quoted(secret, times_quoted):
    text = {"password": secret, "code": 1}
    printed = f"body {text!r}"
    for _ in range(times_quoted):
        text = json.dumps(text)
    for clean in (logs.redact(f"body {text}"), logs.redact(printed), logs.redact(f"body {text}"[:-12])):
        assert "redacted" in clean and "PART" not in clean, clean


@pytest.mark.parametrize("times_quoted", [1, 2, 3, 4])
@pytest.mark.parametrize("secret", ["", "PART1", "PART1\\", "PART1\\\\", 'PART1"', 'PART1\\"', '"PART1"PART2\\'])
def test_what_surrounds_a_secret_stays_however_often_it_was_quoted(secret, times_quoted):
    text = {"user": "ana", "password": secret, "code": "kept-1"}
    for _ in range(times_quoted):
        text = json.dumps(text)
    clean = logs.redact(f"before {text} after")
    assert "PART" not in clean and "ana" in clean and "kept-1" in clean and clean.endswith("after"), clean


def test_only_the_secret_leaves_a_json_body():
    clean = logs.redact('{"user": "ana", "password": "SuperSecret1", "code": 401}')
    assert "SuperSecret1" not in clean and '"user": "ana"' in clean and '"code": 401' in clean


def test_ordinary_text_is_kept():
    text = "job job_12 failed: 3 tokens left, asset v2 (secretaria.glb)"
    assert logs.redact(text) == text


def test_extra_fields_and_the_request_id_are_printed_in_both_formats():
    token = logs.request_id.set("req-12345678")
    try:
        record = _record("gateway call failed", http_status=502, err="boom", api_key="sk-visible-key")
        text = logs.TextFormatter().format(record)
        line = json.loads(logs.JsonFormatter("assetforge-api").format(record))
    finally:
        logs.request_id.reset(token)
    assert "http_status=502" in text and "err=boom" in text and "request_id=req-12345678" in text and "visible" not in text
    assert line["service"] == "assetforge-api" and line["http_status"] == 502 and line["request_id"] == "req-12345678" and line["api_key"] == "[redacted]"


def test_memory_is_bounded_newest_first_and_filtered():
    memory = logs.LogMemory(size=3)
    for n in range(5):
        memory.emit(_record("line %d", n, job=f"job_{n}"))
    assert [e["msg"] for e in memory.read()] == ["line 4", "line 3", "line 2"]
    assert [e["msg"] for e in memory.read(text="JOB_3")] == ["line 3"] and memory.read(level="ERROR") == []


def test_setup_replaces_only_its_own_handlers():
    root = logging.getLogger()
    foreign = logging.NullHandler()
    root.addHandler(foreign)
    try:
        logs.setup_logging("a")
        count = len(root.handlers)
        logs.setup_logging("b")
        assert len(root.handlers) == count and foreign in root.handlers
    finally:
        root.removeHandler(foreign)
    with pytest.raises(ValueError):
        logs.set_level("loud")
