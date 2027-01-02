"""Structured answers through the HTS AI Gateway: cache, history, waits after a refusal, and the worker proxy.

The real httpx client talks to a local stub that speaks the gateway's OpenAI protocol; the AssetForge key picks how the stub behaves.
"""

from __future__ import annotations

import base64
import io
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from assetforge_api.ai.answers import day_start, next_day
from assetforge_api.main import create_app
from assetforge_api.models import Job
from PIL import Image

from conftest import make_settings

API = "/api/v1"
SPEC = {"name": "casa teste", "category": "house", "wall_kind": "stucco", "roof_kind": "shingles", "palette": {
    "wall": "#E8D1AC", "trim": "#EFE1C6", "roof": "#5A5F66", "door": "#3A3E44", "frame": "#3A3E44"},
    "wings": [{"name": "main", "w": 8.0, "d": 6.0, "floors": 2, "fh": 2.9, "roof": "gable", "door_side": "front"}], "features": []}


class Stub(BaseHTTPRequestHandler):
    """The gateway (OpenAI protocol); the key picks the behaviour."""

    calls: list[tuple[str, str]] = []
    answer: dict = {}
    bodies: list[dict] = []
    finish = "stop"
    text: str | None = None  # a raw answer instead of ``answer``

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: dict, headers: dict | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _key(self) -> str:
        return (self.headers.get("Authorization") or "").removeprefix("Bearer ")

    def _fault(self, key: str) -> bool:
        if "budget" in key:  # the key's budget is spent (it renews with the budget period, not in seconds)
            self._send(400, {"error": {"message": "Budget has been exceeded! Current cost: 5.1, Max budget: 5.0", "type": "budget_exceeded", "code": "400"}})
            return True
        if "quota" in key:  # per-key rpm/tpm limit
            self._send(429, {"error": {"message": "Max parallel request limit reached", "code": "429"}}, {"retry-after": "17"})
            return True
        if "reject" in key:
            self._send(400, {"error": {"message": "The specified schema produces a constraint that has too many states", "code": "400"}})
            return True
        if "bad" in key:
            self._send(401, {"error": {"message": "Authentication Error, Invalid proxy server token passed", "code": "401"}})
            return True
        return False

    def do_GET(self):  # noqa: N802
        key = self._key()
        Stub.calls.append(("list", key))
        if "bad" in key:  # listing models costs nothing: only an invalid key fails here
            self._fault(key)
            return
        if self.path == "/v1/models":
            self._send(200, {"data": [{"id": "assetforge"}, {"id": "assetforge-vision"}]})
        else:
            self._send(404, {})

    def do_POST(self):  # noqa: N802
        key = self._key()
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Stub.calls.append(("gen", key))
        Stub.bodies.append(body)
        if self._fault(key):
            return
        if self.path != "/v1/chat/completions":
            self._send(404, {})
            return
        assert body["response_format"]["type"] == "json_schema"
        assert any(p.get("type") == "image_url" and p["image_url"]["url"].startswith("data:image/") for p in body["messages"][1]["content"]), "images inline"
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": Stub.text or json.dumps(Stub.answer)}, "finish_reason": Stub.finish}],
                         "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500}})


@pytest.fixture
def stub():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Stub.calls, Stub.bodies, Stub.answer = [], [], SPEC
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def app(tmp_path, stub):
    a = create_app(make_settings(tmp_path, llm_gateway_url=stub, llm_gateway_key="sk-GOODKEY0001"), start_reaper=False)
    yield a
    a.state.db.dispose()


def _use_key(app, key: str) -> None:
    app.state.settings.llm_gateway_key = key


def _ref(client, admin) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "PNG")
    return client.post(f"{API}/references", headers=admin, files={"file": ("a.png", buf.getvalue(), "image/png")}).json()["id"]


def _agent_lease(client, admin, make_worker):
    ref = _ref(client, admin)
    r = client.post(f"{API}/jobs", headers=admin, json={"name": "agente", "job_type": "agent.building", "params": {"reference_ids": [ref]}})
    assert r.status_code == 201, r.text
    w = make_worker(features=("procedural.building", "trimesh", "blender", "agent.building"))
    lease = w.lease()
    assert lease and lease["job_id"] == r.json()["id"]
    return w, lease, ref


def _ask(w, lease, ref, **extra):
    return w.client.post(f"{API}/worker/jobs/{lease['job_id']}/ai", headers=w.headers,
                         json={"lease_token": lease["lease_token"], "task": "spec", "reference_ids": [ref], **extra})


# ---------------------------------------------------------------------------------------------------------- unit
def test_quota_day_is_utc():
    now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
    assert day_start(now) == datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)
    assert next_day(now) == datetime(2026, 11, 27, 0, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------------------------------------- answers
def test_an_identical_request_is_answered_from_the_cache(client, admin, make_worker):
    w, lease, ref = _agent_lease(client, admin, make_worker)
    first = _ask(w, lease, ref)
    assert first.status_code == 200, first.text
    assert first.json()["data"]["wings"][0]["name"] == "main" and first.json()["cached"] is False and first.json()["total_tokens"] == 1500
    assert first.json()["provider"] == "hts-gateway" and first.json()["model"] == "assetforge-vision" == Stub.bodies[-1]["model"]
    calls = len(Stub.calls)
    again = _ask(w, lease, ref)
    assert again.json()["cached"] is True and again.json()["data"] == first.json()["data"] and len(Stub.calls) == calls
    history = client.get(f"{API}/ai/requests", headers=admin).json()
    assert [h["status"] for h in history] == ["cache", "ok"] and all("sk-" not in json.dumps(h) for h in history)


def test_a_rate_limit_tells_the_worker_how_long_to_wait(app, client, admin, make_worker):
    _use_key(app, "sk-quotaKEY001")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    r = _ask(w, lease, ref)
    assert r.status_code == 429 and 14 <= r.json()["retry_after_s"] <= 17  # Retry-After of the gateway
    assert client.get(f"{API}/ai/requests", headers=admin).json()[0]["status"] == "quota"


def test_spent_budget_waits_for_the_next_day_without_using_an_attempt(app, client, admin, make_worker):
    _use_key(app, "sk-budgetKEY01")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    r = _ask(w, lease, ref)
    now = datetime.now(timezone.utc)
    assert r.status_code == 429 and abs(r.json()["retry_after_s"] - (next_day(now) - now).total_seconds()) < 5
    f = client.post(f"{API}/worker/jobs/{lease['job_id']}/fail", headers=w.headers,
                    json={"lease_token": lease["lease_token"], "error": "cota", "retryable": True, "quota_wait_s": 3600})
    assert f.json()["status"] == "queued"
    with app.state.db.session() as db:
        job = db.get(Job, lease["job_id"])
        assert job.max_attempts == 3 and job.not_before is not None


def test_a_refused_key_waits_for_an_administrator(app, client, admin, make_worker):
    _use_key(app, "sk-badREVOKED1")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    r = _ask(w, lease, ref)
    assert r.status_code == 429 and r.json()["retry_after_s"] > 500 and "sk-bad" not in r.text
    status = client.get(f"{API}/ai/status", headers=admin).json()
    assert status["configured"] and not status["ready"] and "recusada" in status["reason"]


def test_an_answer_that_is_not_json_is_not_cached(app, client, admin, make_worker, monkeypatch):
    w, lease, ref = _agent_lease(client, admin, make_worker)
    monkeypatch.setattr(Stub, "text", "I cannot do that", raising=False)
    assert _ask(w, lease, ref).status_code == 429
    monkeypatch.setattr(Stub, "text", None)
    Stub.answer = SPEC
    assert _ask(w, lease, ref).json()["cached"] is False


def test_request_rejected_by_the_gateway_is_an_error_not_a_wait(app, client, admin, make_worker):
    _use_key(app, "sk-rejectKEY01")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    r = _ask(w, lease, ref)
    assert r.status_code == 502 and "too many states" in r.json()["detail"]


# ---------------------------------------------------------------------------------------------------------- proxy rules
def test_proxy_needs_the_lease_and_an_agent_job(client, admin, make_worker, job_body):
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, {**lease, "lease_token": "wrong"}, ref).status_code == 409
    client.post(f"{API}/jobs", headers=admin, json=job_body())
    w2 = make_worker()
    l2 = w2.lease()
    assert _ask(w2, l2, ref).status_code == 403  # a normal building job may not spend AI quota
    bad = w.client.post(f"{API}/worker/jobs/{lease['job_id']}/ai", headers=w.headers,
                        json={"lease_token": lease["lease_token"], "task": "critique", "reference_ids": [ref], "spec": SPEC, "renders_b64": ["bm90IGFuIGltYWdl"]})
    assert bad.status_code == 422  # renders must be real PNG/JPEG


def _object_lease(client, admin, make_worker, ref):
    r = client.post(f"{API}/jobs", headers=admin, json={"name": "Axe", "job_type": "agent.object", "params": {"reference_ids": [ref]}})
    assert r.status_code == 201, r.text
    w = make_worker(features=("blender", "agent.object", "agent.object-cut"))
    return w, w.lease()


def test_object_agent_asks_for_a_script_with_measurements_and_little_thinking(client, admin, make_worker):
    buf = io.BytesIO()
    cut_out = Image.new("RGBA", (100, 200), (0, 0, 0, 0))
    cut_out.paste("#aa3311", (40, 20, 60, 180))
    cut_out.save(buf, "PNG")
    ref = client.post(f"{API}/references", headers=admin, files={"file": ("a.png", buf.getvalue(), "image/png")}).json()["id"]
    w, lease = _object_lease(client, admin, make_worker, ref)
    Stub.answer = {"subject": "axe", "camera_around": 0, "camera_above": 0, "code": "box('a', (1, 1, 1))"}
    assert _ask(w, lease, ref, task="object_code", subject="Axe").json()["data"]["code"] == Stub.answer["code"]
    text = Stub.bodies[-1]["messages"][1]["content"][0]["text"]
    assert Stub.bodies[-1]["reasoning_effort"] == "low" and "width : height = 0.125 : 1" in text and '"Axe"' in text
    Stub.answer = {"score": 6, "issues": [], "camera_around": 0, "camera_above": 0, "code": "x"}
    render = base64.b64encode(buf.getvalue()).decode()
    r = _ask(w, lease, ref, task="object_review", renders_b64=[render] * 3, code="box('a', (1, 1, 1))", facts="12 triangles")
    assert r.status_code == 200 and "outline overlap with the reference: 100%" in Stub.bodies[-1]["messages"][1]["content"][0]["text"]
    assert len(Stub.bodies[-1]["messages"][1]["content"]) == 1 + 1 + 3


def test_an_answer_over_the_token_limit_is_an_error_not_a_wait(client, admin, make_worker, monkeypatch):
    w, lease = _object_lease(client, admin, make_worker, ref := _ref(client, admin))
    monkeypatch.setattr(Stub, "finish", "length")
    monkeypatch.setattr(Stub, "text", '{"subject": "axe", "code": "box(')
    r = _ask(w, lease, ref, task="object_code")
    assert r.status_code == 502 and "limite de tokens" in r.json()["detail"] and Stub.bodies[-1]["max_tokens"] > 9000


def test_a_worker_without_cut_gets_no_object_job(client, admin, make_worker):
    client.post(f"{API}/jobs", headers=admin, json={"name": "Axe", "job_type": "agent.object", "params": {"reference_ids": [_ref(client, admin)]}})
    assert make_worker(features=("blender", "agent.object")).lease() is None


def test_each_job_type_may_only_ask_its_own_questions_about_its_own_pictures(client, admin, make_worker):
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref, task="object_code").status_code == 403
    w2, lease2 = _object_lease(client, admin, make_worker, ref)
    assert _ask(w2, lease2, ref, task="spec").status_code == 403
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "black").save(buf, "PNG")
    other = client.post(f"{API}/references", headers=admin, files={"file": ("b.png", buf.getvalue(), "image/png")}).json()["id"]
    assert _ask(w2, lease2, other, task="object_code").status_code == 403


def test_agent_job_defaults_come_from_panel_settings(client, admin):
    client.put(f"{API}/ai/settings", headers=admin, json={"agent_iterations": 1, "target_score": 7.5})
    ref = _ref(client, admin)
    j = client.post(f"{API}/jobs", headers=admin, json={"name": "a", "job_type": "agent.building", "params": {"reference_ids": [ref]}}).json()
    assert j["params"]["max_iterations"] == 1 and j["params"]["target_score"] == 7.5
    s = client.get(f"{API}/ai/settings", headers=admin).json()
    assert s == {"agent_iterations": 1, "target_score": 7.5}
    legacy = client.post(f"{API}/jobs", headers=admin, json={"name": "a", "job_type": "agent.building", "params": {"reference_ids": [ref], "provider": "gemini"}})
    assert legacy.status_code == 201 and "provider" not in legacy.json()["params"]  # jobs saved by older versions still load
    missing = client.post(f"{API}/jobs", headers=admin, json={"name": "a", "job_type": "agent.building", "params": {"reference_ids": ["ref_000000000000"]}})
    assert missing.status_code == 404


def test_schema_sent_to_the_gateway_is_simplified(client, admin, make_worker):
    from assetforge_api.ai.gateway import simplify_schema
    from assetforge_vision import llm_spec

    out = json.dumps(simplify_schema(llm_spec.CRITIQUE_SCHEMA))
    assert all(x not in out for x in ('"minimum"', '"maxItems"', '"pattern"')) and '"enum"' in out
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref).status_code == 200
    sent = json.dumps(Stub.bodies[-1]["response_format"])
    assert '"minimum"' not in sent and '"maxItems"' not in sent
