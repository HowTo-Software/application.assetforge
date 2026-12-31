"""HTS AI Gateway: every AI consultation of the API goes through it (a real HTTP server speaking the OpenAI protocol stands in for it)."""

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from assetforge_api.ai import gateway, vision
from assetforge_api.main import create_app
from fastapi.testclient import TestClient
from PIL import Image

from conftest import ADMIN_PW, make_settings

API = "/api/v1"
KEY = "sk-assetforge-test-key"
IDENT = json.dumps({"subject": "bolt-action rifle", "kind": "weapon", "description": "A wooden rifle", "colors": ["brown"],
                    "isolated_object": True, "confidence": 0.9})
SEEN: list[dict] = []


class FakeGateway(BaseHTTPRequestHandler):
    models = ["assetforge-vision", "assetforge"]
    info = None  # GET /v1/model/info payload; None = the gateway does not offer it (404)
    answer = IDENT
    status = 200

    def _json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self._json(401, {"error": "bad key"})
        if self.path == "/v1/models":
            return self._json(200, {"data": [{"id": m} for m in self.models]})
        if self.path == "/v1/model/info" and type(self).info is not None:
            return self._json(200, {"data": type(self).info})
        self._json(404, {})

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self._json(401, {"error": "bad key"})
        SEEN.append(body)
        if type(self).status != 200:
            return self._json(type(self).status, {"error": "boom"})
        self._json(200, {"model": "real-model-behind", "choices": [{"message": {"content": type(self).answer}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}})

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    SEEN.clear()
    FakeGateway.models, FakeGateway.info, FakeGateway.answer, FakeGateway.status = ["assetforge-vision", "assetforge"], None, IDENT, 200
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeGateway)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def gw_client(tmp_path, server):
    app = create_app(make_settings(tmp_path, llm_gateway_url=server, llm_gateway_key=KEY), start_reaper=False)
    with TestClient(app) as c:
        yield c


def _login(c):
    r = c.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _ref(c, h):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "PNG")
    return c.post(f"{API}/references", headers=h, files={"file": ("a.png", buf.getvalue(), "image/png")}).json()["id"]


def test_the_gateway_is_the_only_vision_backend_and_reports_its_aliases(gw_client, server):
    h = _login(gw_client)
    s = gw_client.get(f"{API}/vision/status", headers=h).json()
    assert s["enabled"] and s["ready"] and s["model"] == "assetforge-vision" and "assetforge" not in json.dumps(s).replace("assetforge-vision", "")
    v = gw_client.get(f"{API}/shipments/vision", headers=h).json()
    assert v["ready"] and v["default"] == "assetforge-vision" and [m["model"] for m in v["items"]] == ["assetforge-vision", "assetforge"]


def test_image_readers_are_the_chat_models_the_key_lists(gw_client):
    h = _login(gw_client)
    FakeGateway.models = ["coder", "embed", "gpt-image-2", "gpt-4o-mini-tts", "rerank", "vision", "assetforge-vision", "gpt-5.5"]
    v = gw_client.get(f"{API}/shipments/vision", headers=h).json()  # no /model/info: non-chat names are left out
    assert [m["model"] for m in v["items"]] == ["assetforge-vision", "coder", "vision", "gpt-5.5"] and v["items"][0]["default"]
    FakeGateway.info = [{"model_name": "coder", "model_info": {"mode": "chat", "supports_vision": False}},
                        {"model_name": "vision", "model_info": {"mode": "chat", "supports_vision": True}},
                        {"model_name": "gpt-5.5", "model_info": {"mode": "embedding"}}]
    items = {m["model"]: m["vision"] for m in gw_client.get(f"{API}/shipments/vision", headers=h).json()["items"]}
    assert items == {"assetforge-vision": None, "coder": False, "vision": True}  # the gateway's own word wins over the name
    FakeGateway.models = ["vision"]
    v = gw_client.get(f"{API}/shipments/vision", headers=h).json()
    assert not v["ready"] and "assetforge-vision" in v["reason"] and [m["model"] for m in v["items"]] == ["vision"]


def test_a_shipment_reads_with_the_chosen_model_only(gw_client):
    h = _login(gw_client)
    FakeGateway.models = ["assetforge-vision", "vision"]
    assert gw_client.post(f"{API}/shipments", headers=h, json={"name": "x", "upload_id": "upl_000000000000", "vision": "bad model!"}).status_code == 422
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "PNG")
    vision.identify(gw_client.app.state.settings, buf.getvalue(), (64, 64), model="vision")
    assert SEEN[-1]["model"] == "vision"
    with pytest.raises(Exception, match="not-offered"):
        vision.check_model(gw_client.app.state.settings, "not-offered")


def test_missing_alias_is_reported_not_silently_used(gw_client):
    FakeGateway.models = ["something-else"]
    s = gw_client.get(f"{API}/vision/status", headers=_login(gw_client)).json()
    assert s["ready"] is False and "assetforge-vision" in json.dumps(s)


def test_describe_goes_through_the_gateway_with_our_alias_and_validates_the_answer(gw_client):
    FakeGateway.answer = json.dumps(dict(category="house", subject="casa", isolated_object=True, house=dict(
        floors=2, roof_type="hip", roof_color="dark_gray", wall_material="brick", wall_color="brick_red", lower_wall_material="none",
        lower_wall_color="none", trim_color="cream", door_color="orange", door_position="right", windows_front_per_floor=[1, 2],
        porch="portico", garage=False, garage_side="none", chimney=False, volumes="single", bay_window=True)))
    h = _login(gw_client)
    start = gw_client.post(f"{API}/vision/describe", headers=h, json={"reference_id": _ref(gw_client, h)})
    assert start.status_code == 202 and start.json()["id"].startswith("vis_")
    for _ in range(50):
        r = gw_client.get(f"{API}/vision/describe/{start.json()['id']}", headers=h).json()
        if r["status"] != "running" and r["status"] != "queued":
            break
        time.sleep(0.1)
    assert r["status"] == "succeeded" and r["valid"] and r["description"]["roof_type"] == "hip"
    body = SEEN[-1]
    assert body["model"] == "assetforge-vision" and body["max_tokens"] > 3000  # our alias; the answer budget includes the reasoning tokens
    parts = body["messages"][-1]["content"]
    assert parts[1]["type"] == "image_url" and parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_gateway_failure_becomes_a_readable_error(gw_client):
    FakeGateway.status = 500
    settings = gw_client.app.state.settings
    with pytest.raises(gateway.GatewayError, match="HTTP 500"):
        gateway.chat(settings, "s", "p", timeout_s=5)
    FakeGateway.status = 200
    wrong = settings.model_copy(update={"llm_gateway_key": "wrong"})
    with pytest.raises(gateway.GatewayError, match="chave recusada"):
        gateway.chat(wrong, "s", "p", timeout_s=5)


def test_read_with_the_shipment_pipeline_uses_the_gateway(gw_client):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "PNG")
    res = vision.identify(gw_client.app.state.settings, buf.getvalue(), (64, 64))
    assert res["valid"] and res["open"] and res["subject"] == "bolt-action rifle" and res["model"] == "real-model-behind"


def test_text_planner_goes_through_the_gateway(gw_client):
    FakeGateway.answer = '```json\n{"floors": 3}\n```'
    h = _login(gw_client)
    r = gw_client.post(f"{API}/plan", headers=h, json={"description": "prédio de três andares", "use_llm": True}).json()
    assert r["llm_configured"] and r["source"] == "llm" and r["params"]["floors"] == 3
    assert SEEN[-1]["model"] == "assetforge"  # the text alias, no image
    FakeGateway.answer = "not json"
    r = gw_client.post(f"{API}/plan", headers=h, json={"description": "prédio de três andares", "use_llm": True}).json()
    assert r["source"] != "llm" and any("LLM indisponível" in n for n in r["notes"])  # falls back to the rules, never to an unchecked answer


def test_without_a_gateway_nothing_changes(client, admin):
    assert client.get(f"{API}/vision/status", headers=admin).json()["enabled"] is False
    status = client.get(f"{API}/ai/status", headers=admin).json()
    assert status["configured"] is False and status["ready"] is False and "url" not in status
    assert client.post(f"{API}/ai/test", headers=admin).json()["ok"] is False
    assert client.get(f"{API}/ai/requests", headers=admin).json() == []  # nothing was asked


def test_only_administrators_see_the_gateway_address_and_nobody_the_key(gw_client, server):
    h = _login(gw_client)
    gw_client.post(f"{API}/auth/users", headers=h, json={"username": "eye", "password": "viewer-pass-12", "role": "viewer"})
    viewer = {"Authorization": f"Bearer {gw_client.post(f'{API}/auth/login', json={'username': 'eye', 'password': 'viewer-pass-12'}).json()['access_token']}"}
    mine, theirs = (gw_client.get(f"{API}/ai/status", headers=x) for x in (h, viewer))
    assert mine.json()["url"] == server and mine.json()["ready"] and "url" not in theirs.json() and theirs.json()["ready"]
    assert KEY not in mine.text + theirs.text + gw_client.get(f"{API}/ai/models", headers=h).text
    assert {m["model"]: m["use"] for m in gw_client.get(f"{API}/ai/models", headers=h).json()["items"]} == {"assetforge-vision": "vision", "assetforge": "text"}
    assert gw_client.post(f"{API}/ai/test", headers=viewer).status_code == 403


def test_connection_test_is_a_real_answer_and_is_recorded(gw_client):
    h = _login(gw_client)
    FakeGateway.answer = "ready"
    assert gw_client.post(f"{API}/ai/test", headers=h).json()["model"] == "real-model-behind" and SEEN[-1]["model"] == "assetforge"
    FakeGateway.status = 400
    assert gw_client.post(f"{API}/ai/test", headers=h).json()["ok"] is False
    assert [x["status"] for x in gw_client.get(f"{API}/ai/requests", headers=h).json()] == ["error", "ok"]
    assert gw_client.get(f"{API}/ai/usage", headers=h).json()["week"] == {"requests": 1, "tokens": 18, "failed": 1}


def test_a_long_rate_limit_is_not_retried_in_place(gw_client, monkeypatch):
    settings, calls = gw_client.app.state.settings, []
    import httpx

    def limited(request):
        calls.append(request)
        return httpx.Response(429, headers={"retry-after": "40"}, json={"error": "slow down"})

    with pytest.raises(gateway.QuotaError) as exc:
        gateway.chat(settings, "", "p", transport=httpx.MockTransport(limited))
    assert exc.value.retry_after_s == 40 and not exc.value.budget and len(calls) == 1
