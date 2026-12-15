"""Vision endpoints against a stub of the LiteLLM gateway (a real HTTP server speaking the OpenAI protocol), plus the description -> kit job path."""

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from assetforge_api.main import create_app
from fastapi.testclient import TestClient
from PIL import Image

from conftest import ADMIN_PW, make_settings

API = "/api/v1"
KEY = "sk-vision-test-key"
ANSWER = json.dumps(dict(floors=2, roof_type="hip", roof_color="dark_gray", wall_material="brick", wall_color="brick_red", lower_wall_material="none",
                         lower_wall_color="none", trim_color="cream", door_color="orange", door_position="right", windows_front_per_floor=[1, 2],
                         porch="portico", garage=False, garage_side="none", chimney=False, volumes="single", bay_window=True))


class StubGateway(BaseHTTPRequestHandler):
    answer = f"```json\n{ANSWER}\n```"

    def _json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path == "/v1/models":
            return self._json(200, {"data": [{"id": "assetforge-vision"}, {"id": "assetforge"}]})
        self._json(404, {})

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.headers.get("Authorization") == f"Bearer {KEY}" and body["model"] == "assetforge-vision"
        self._json(200, {"model": "stub", "choices": [{"message": {"content": type(self).answer}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 90, "total_tokens": 100}})

    def log_message(self, *a):
        pass


@pytest.fixture
def vlm_client(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), StubGateway)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = create_app(make_settings(tmp_path, llm_gateway_url=f"http://127.0.0.1:{srv.server_port}", llm_gateway_key=KEY), start_reaper=False)
    with TestClient(app) as c:
        yield c
    srv.shutdown()


def _login(c):
    r = c.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _ref(c, h):
    buf = io.BytesIO()
    Image.new("RGB", (128, 128), "white").save(buf, "PNG")
    return c.post(f"{API}/references", headers=h, files={"file": ("a.png", buf.getvalue(), "image/png")}).json()["id"]


def _analyse(c, h) -> dict:
    start = c.post(f"{API}/vision/describe", headers=h, json={"reference_id": _ref(c, h)})
    assert start.status_code == 202 and start.json()["id"].startswith("0.vis_")
    for _ in range(100):
        r = c.get(f"{API}/vision/describe/{start.json()['id']}", headers=h).json()
        if r["status"] not in ("queued", "running"):
            return r
        time.sleep(0.05)
    raise AssertionError("the analysis did not finish")


def test_status_reports_the_gateway_or_that_it_is_disabled(client, admin, vlm_client):
    assert client.get(f"{API}/vision/status", headers=admin).json()["enabled"] is False
    h = _login(vlm_client)
    s = vlm_client.get(f"{API}/vision/status", headers=h).json()
    assert s["enabled"] and s["ready"] and s["model"] == "assetforge-vision" and s["device"] == "gateway"
    assert client.post(f"{API}/vision/describe", headers=admin, json={"reference_id": "ref_000000000000"}).status_code == 503


def test_describe_validates_the_model_answer_and_picks_a_base_house(vlm_client):
    h = _login(vlm_client)
    r = _analyse(vlm_client, h)
    assert r["status"] == "succeeded" and r["valid"] and r["description"]["roof_type"] == "hip" and r["base"] == "ref05"
    assert vlm_client.get(f"{API}/vision/describe/0.vis_bbbbbbbbbbbb", headers=h).status_code == 404  # unknown analysis
    assert vlm_client.get(f"{API}/vision/describe/7.vis_aaaaaaaaaaaa", headers=h).status_code == 404  # unknown backend index
    assert vlm_client.get(f"{API}/vision/describe/not_an_id", headers=h).status_code == 422
    assert vlm_client.post(f"{API}/vision/describe", headers=h, json={"reference_id": "../etc"}).status_code == 422


def test_invalid_model_answer_is_reported_not_trusted(vlm_client, monkeypatch):
    h = _login(vlm_client)
    monkeypatch.setattr(StubGateway, "answer", '{"floors": 9, "roof_type": "dome"}')
    r = _analyse(vlm_client, h)
    assert r["status"] == "succeeded" and r["valid"] is False and r["error"]
    assert "description" not in r  # nothing from an invalid answer is trusted


def test_preview_and_job_creation_validate_the_description(vlm_client):
    h = _login(vlm_client)
    desc = json.loads(ANSWER)
    p = vlm_client.post(f"{API}/vision/preview", headers=h, json={"description": desc}).json()
    assert p["valid"] and p["base"] == "ref05"
    assert vlm_client.post(f"{API}/vision/preview", headers=h, json={"description": {**desc, "wall_color": "magenta"}}).status_code == 422
    ok = vlm_client.post(f"{API}/jobs", headers=h, json={"name": "casa", "quality_profile": "stylized_detailed", "formats": ["glb"],
                                                           "params": {"category": "house", "house_description": desc, "construction_stage": 6}})
    assert ok.status_code == 201, ok.text
    bad = vlm_client.post(f"{API}/jobs", headers=h, json={"name": "casa", "params": {"category": "house", "house_description": {**desc, "floors": 7}}})
    assert bad.status_code == 422


def test_describe_reports_category_and_route_for_non_houses(vlm_client, monkeypatch):
    h = _login(vlm_client)
    monkeypatch.setattr(StubGateway, "answer", '{"category": "vehicle", "subject": "red car", "isolated_object": true, "house": null}')
    r = _analyse(vlm_client, h)
    assert r["valid"] and r["category"] == "vehicle" and r["route"]["mode"] == "fallback" and "description" not in r
    monkeypatch.setattr(StubGateway, "answer", '{"category": "other", "subject": "a map", "isolated_object": false, "house": null}')
    assert _analyse(vlm_client, h)["route"]["mode"] == "none"
