"""Cloud AI through the LiteLLM gateway: key pool, fail-over, quotas/budgets, cache and the worker proxy.

The provider is exercised through its real httpx client against a local stub that speaks the gateway's OpenAI protocol (``/v1/models`` and
``/v1/chat/completions``), selected by the key's ``base_url``. No real key and no network access are needed.
"""

from __future__ import annotations

import io
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from assetforge_api.ai.crypto import decrypt, encrypt
from assetforge_api.ai.router import day_start, next_day
from assetforge_api.models import AiKey, Job
from PIL import Image

API = "/api/v1"
SPEC = {"name": "casa teste", "category": "house", "wall_kind": "stucco", "roof_kind": "shingles", "palette": {
    "wall": "#E8D1AC", "trim": "#EFE1C6", "roof": "#5A5F66", "door": "#3A3E44", "frame": "#3A3E44"},
    "wings": [{"name": "main", "w": 8.0, "d": 6.0, "floors": 2, "fh": 2.9, "roof": "gable", "door_side": "front"}], "features": []}


class Stub(BaseHTTPRequestHandler):
    """A LiteLLM gateway (OpenAI protocol); the API key picks the behaviour."""

    calls: list[tuple[str, str]] = []
    answer: dict = {}
    bodies: list[dict] = []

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
        if "budget" in key:  # LiteLLM: the key's budget is spent (it renews with the budget period, not in seconds)
            self._send(400, {"error": {"message": "Budget has been exceeded! Current cost: 5.1, Max budget: 5.0", "type": "budget_exceeded", "code": "400"}})
            return True
        if "quota" in key:  # LiteLLM: per-key rpm/tpm limit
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
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": json.dumps(Stub.answer)}}],
                         "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500}})


@pytest.fixture
def stub():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Stub.calls, Stub.bodies, Stub.answer = [], [], SPEC
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def _key(client, admin, stub, api_key="sk-GOODKEY0001", **over):
    body = {"api_key": api_key, "label": api_key[-6:], "base_url": stub, **over}
    r = client.post(f"{API}/ai/keys", headers=admin, json=body)
    assert r.status_code == 201, r.text
    return r.json()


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
def test_key_encryption_roundtrip_and_secret_change():
    tok = encrypt("s" * 40, "sk-SECRET")
    assert "sk-SECRET" not in tok and decrypt("s" * 40, tok) == "sk-SECRET"
    with pytest.raises(ValueError):
        decrypt("other" * 10, tok)


def test_quota_day_is_utc():
    now = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
    assert day_start(now) == datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)
    assert next_day(now) == datetime(2026, 11, 27, 0, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------------------------------------- admin
def test_keys_are_tested_before_saving_stored_encrypted_and_never_returned(app, client, admin, stub):
    probe = client.post(f"{API}/ai/models", headers=admin, json={"api_key": "sk-GOODKEY0001", "base_url": stub}).json()
    assert probe["ok"] and probe["suggested"] == "assetforge-vision"
    assert [m["name"] for m in probe["models"]] == ["assetforge", "assetforge-vision"]
    bad = client.post(f"{API}/ai/keys", headers=admin, json={"api_key": "sk-badKEY00001", "base_url": stub})
    assert bad.status_code == 400  # a key that does not work is never stored
    assert client.post(f"{API}/ai/keys", headers=admin, json={"api_key": "sk-GOODKEY0001"}).status_code == 422  # the gateway URL is required
    assert client.post(f"{API}/ai/keys", headers=admin, json={"provider": "gemini", "api_key": "AIzaGOODKEY0001", "base_url": stub}).status_code == 422
    k = _key(client, admin, stub)
    assert k["provider"] == "litellm" and k["supported"] and k["model"] == "assetforge-vision" and k["key_hint"] == "…0001"
    assert "api_key" not in k and "key_enc" not in k and k["rpm_limit"] == 0 and k["rpd_limit"] == 0
    listing = client.get(f"{API}/ai/keys", headers=admin)
    assert "sk-GOODKEY0001" not in listing.text and "key_enc" not in listing.text
    with app.state.db.session() as db:
        row = db.get(AiKey, k["id"])
        assert "sk-GOODKEY0001" not in row.key_enc
    assert client.post(f"{API}/ai/keys/{k['id']}/test", headers=admin).json()["ok"]
    assert client.patch(f"{API}/ai/keys/{k['id']}", headers=admin, json={"priority": 5, "rpm_limit": 2}).json()["priority"] == 5
    assert client.delete(f"{API}/ai/keys/{k['id']}", headers=admin).status_code == 204
    assert client.get(f"{API}/ai/keys", headers=admin).json() == []


def test_keys_admin_requires_admin(client, admin):
    client.post(f"{API}/auth/users", headers=admin, json={"username": "oper", "password": "operator-pass-1", "role": "operator"})
    r = client.post(f"{API}/auth/login", json={"username": "oper", "password": "operator-pass-1"})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get(f"{API}/ai/keys", headers=h).status_code == 403
    assert client.post(f"{API}/ai/keys", headers=h, json={"api_key": "sk-GOODKEY0001", "base_url": "http://gw"}).status_code == 403


# ---------------------------------------------------------------------------------------------------------- pool
def test_failover_to_the_next_key_when_one_is_out_of_quota(app, client, admin, stub, make_worker):
    q = _key(client, admin, stub, api_key="sk-quotaKEY001", priority=1)
    ok = _key(client, admin, stub, api_key="sk-GOODKEY0002", priority=2)
    w, lease, ref = _agent_lease(client, admin, make_worker)
    r = _ask(w, lease, ref)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["wings"][0]["name"] == "main" and r.json()["cached"] is False and r.json()["total_tokens"] == 1500
    keys = {k["id"]: k for k in client.get(f"{API}/ai/keys", headers=admin).json()}
    assert keys[q["id"]]["cooldown_until"] and not keys[ok["id"]]["cooldown_until"]  # rate limit: cooldown from Retry-After (17 s)
    before = [c for c in Stub.calls if c == ("gen", "sk-quotaKEY001")]
    assert _ask(w, lease, ref, category_hint="apartment").status_code == 200
    assert [c for c in Stub.calls if c == ("gen", "sk-quotaKEY001")] == before  # the cooling key is skipped
    hist = client.get(f"{API}/ai/requests", headers=admin).json()
    assert {h["status"] for h in hist} == {"ok", "quota"} and all("sk-" not in json.dumps(h) for h in hist)


def test_spent_budget_cools_until_the_next_day_and_job_waits(app, client, admin, stub, make_worker):
    k = _key(client, admin, stub, api_key="sk-budgetKEY01")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    r = _ask(w, lease, ref)
    assert r.status_code == 429 and r.json()["retry_after_s"] > 60  # a spent budget is a quota wait, not an error
    cd = datetime.fromisoformat(client.get(f"{API}/ai/keys", headers=admin).json()[0]["cooldown_until"])
    assert abs((cd - next_day(datetime.now(timezone.utc))).total_seconds()) < 5
    # the worker hands the job back without using an attempt: it resumes automatically after the wait
    f = client.post(f"{API}/worker/jobs/{lease['job_id']}/fail", headers=w.headers,
                    json={"lease_token": lease["lease_token"], "error": "cota", "retryable": True, "quota_wait_s": 3600})
    assert f.json()["status"] == "queued"
    with app.state.db.session() as db:
        job = db.get(Job, lease["job_id"])
        assert job.max_attempts == 3 and job.not_before is not None
    assert k["id"]


def test_rpm_limit_and_cache(client, admin, stub, make_worker):
    _key(client, admin, stub, api_key="sk-GOODKEY0003", rpm_limit=1)
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref).status_code == 200
    n = len(Stub.calls)
    again = _ask(w, lease, ref)  # identical request: served from the cache, no provider call, does not count toward the limit
    assert again.status_code == 200 and again.json()["cached"] is True and len(Stub.calls) == n
    other = _ask(w, lease, ref, category_hint="school")  # new prompt, but the per-minute limit (1) is used up
    assert other.status_code == 429 and 30 <= other.json()["retry_after_s"] <= 62


def test_legacy_direct_provider_keys_are_ignored(app, client, admin, stub, make_worker):
    with app.state.db.session() as db:  # a Gemini key stored before the LiteLLM-only change
        db.add(AiKey(provider="gemini", label="old", key_enc=encrypt(app.state.secret, "AIzaOLDKEY0001"), key_hint="…0001", model="gemini-2.5-flash", priority=1))
        db.commit()
    keys = client.get(f"{API}/ai/keys", headers=admin).json()
    assert len(keys) == 1 and keys[0]["supported"] is False
    assert client.get(f"{API}/ai/status", headers=admin).json()["configured"] is False  # the Studio asks for a gateway key
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref).status_code == 429  # nothing usable: the old key is never called
    assert not Stub.calls
    _key(client, admin, stub, api_key="sk-GOODKEY0004", priority=2)
    ok = _ask(w, lease, ref)
    assert ok.status_code == 200 and ok.json()["provider"] == "litellm" and ok.json()["model"] == "assetforge-vision"
    assert Stub.bodies[-1]["model"] == "assetforge-vision"


def test_rejected_key_fails_over_and_status_hides_keys(client, admin, stub, make_worker, app):
    k = _key(client, admin, stub, api_key="sk-GOODKEY0005", priority=1)
    _key(client, admin, stub, api_key="sk-GOODKEY0006", priority=2)
    with app.state.db.session() as db:  # the key was revoked on the gateway after being saved
        db.get(AiKey, k["id"]).key_enc = encrypt(app.state.secret, "sk-badREVOKED1")
        db.commit()
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref).status_code == 200
    st = client.get(f"{API}/ai/status", headers=admin).json()
    assert st["configured"] and st["available"] == 1 and "sk-" not in json.dumps(st)


# ---------------------------------------------------------------------------------------------------------- proxy rules
def test_proxy_needs_the_lease_and_an_agent_job(client, admin, stub, make_worker, job_body):
    _key(client, admin, stub)
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, {**lease, "lease_token": "wrong"}, ref).status_code == 409
    client.post(f"{API}/jobs", headers=admin, json=job_body())
    w2 = make_worker()
    l2 = w2.lease()
    assert _ask(w2, l2, ref).status_code == 403  # a normal building job may not spend AI quota
    bad = w.client.post(f"{API}/worker/jobs/{lease['job_id']}/ai", headers=w.headers,
                        json={"lease_token": lease["lease_token"], "task": "critique", "reference_ids": [ref], "spec": SPEC, "renders_b64": ["bm90IGFuIGltYWdl"]})
    assert bad.status_code == 422  # renders must be real PNG/JPEG


def test_agent_job_defaults_come_from_panel_settings(client, admin):
    client.put(f"{API}/ai/settings", headers=admin, json={"agent_iterations": 1, "target_score": 7.5})
    ref = _ref(client, admin)
    j = client.post(f"{API}/jobs", headers=admin, json={"name": "a", "job_type": "agent.building", "params": {"reference_ids": [ref]}}).json()
    assert j["params"]["max_iterations"] == 1 and j["params"]["target_score"] == 7.5
    s = client.get(f"{API}/ai/settings", headers=admin).json()
    assert s["providers"] == ["litellm"] and "free_only" not in s and "data_notice" not in s
    legacy = client.post(f"{API}/jobs", headers=admin, json={"name": "a", "job_type": "agent.building", "params": {"reference_ids": [ref], "provider": "gemini"}})
    assert legacy.status_code == 201 and "provider" not in legacy.json()["params"]  # jobs built before the LiteLLM-only change still load
    missing = client.post(f"{API}/jobs", headers=admin, json={"name": "a", "job_type": "agent.building", "params": {"reference_ids": ["ref_000000000000"]}})
    assert missing.status_code == 404


def test_request_rejected_by_the_provider_is_an_error_not_a_quota_wait(client, admin, stub, make_worker):
    _key(client, admin, stub, api_key="sk-GOODKEY0007")
    k2 = _key(client, admin, stub, api_key="sk-GOODKEY0008")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref).status_code == 200
    with client.app.state.db.session() as db:
        for k in db.query(AiKey).all():
            k.key_enc = encrypt(client.app.state.secret, "sk-rejectKEY01")
        db.commit()
    r = _ask(w, lease, ref, category_hint="hospital")
    assert r.status_code == 502 and "too many states" in r.json()["detail"]  # no fail-over, no waiting
    assert not any(k["cooldown_until"] for k in client.get(f"{API}/ai/keys", headers=admin).json())
    assert k2["id"]


def test_schema_sent_to_the_gateway_is_simplified(client, admin, stub, make_worker):
    from assetforge_api.ai.providers import simplify_schema
    from assetforge_vision import llm_spec

    out = json.dumps(simplify_schema(llm_spec.CRITIQUE_SCHEMA))
    assert all(x not in out for x in ('"minimum"', '"maxItems"', '"pattern"')) and '"enum"' in out
    _key(client, admin, stub, api_key="sk-GOODKEY0009")
    w, lease, ref = _agent_lease(client, admin, make_worker)
    assert _ask(w, lease, ref).status_code == 200
    sent = json.dumps(Stub.bodies[-1]["response_format"])
    assert '"minimum"' not in sent and '"maxItems"' not in sent
