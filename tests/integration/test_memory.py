"""Reviews become experience in Memória IA through the LLM gateway, and never depend on it."""

from __future__ import annotations

import json

import httpx
import pytest
from assetforge_api import memory
from assetforge_api.main import create_app
from assetforge_api.models import Asset, AssetVersion
from conftest import ADMIN_PW, make_settings
from fastapi.testclient import TestClient

GATEWAY = dict(llm_gateway_url="http://gateway:4000/v1", llm_gateway_key="sk-forge", memory_network="net-1")


class Gateway:
    """Stands in for the gateway; ``reply`` decides each answer."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply = lambda request: httpx.Response(202, json={"results": [{"result": "accepted"}]})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)

    def events(self) -> list[dict]:
        return [json.loads(r.content)["events"][0] for r in self.requests if r.url.path.endswith("/events")]


@pytest.fixture
def gateway(monkeypatch):
    fake, client = Gateway(), httpx.Client
    monkeypatch.setattr(memory.httpx, "Client", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(fake)}))
    return fake


@pytest.fixture
def forge(tmp_path, gateway, request):
    app = create_app(make_settings(tmp_path, **getattr(request, "param", GATEWAY)), start_reaper=False)
    with app.state.db.session() as db:
        db.add(Asset(id="ast_1", name="Secret Client Tower", category="Building", current_version=1, generator_id="g"))
        db.flush()
        db.add(AssetVersion(asset_id="ast_1", version=1, engine="Hunyuan3D 2", triangle_count=1200, manifest={}, note="private note"))
        db.commit()
    with TestClient(app) as c:
        token = c.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_PW}).json()["access_token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c
    app.state.db.dispose()


def review(forge, status: str) -> None:
    r = forge.patch("/api/v1/assets/ast_1", json={"review_status": status})
    assert (r.status_code, r.json()["review_status"]) == (200, status)


def test_review_is_sent_without_anything_that_identifies_the_asset_or_the_reviewer(forge, gateway):
    review(forge, "approved")
    sent = gateway.requests[0]
    assert str(sent.url) == "http://gateway:4000/connectors/memoria/v1/events" and sent.headers["authorization"] == "Bearer sk-forge"
    event = gateway.events()[0]
    assert event["topic"] == ["category:building", "engine:hunyuan3d-2"] and event["feedback"]["verdict"] == "approved"
    assert event["outcome"] == {"metrics": {"triangles": 1200}}
    assert not any(word in sent.content.decode() for word in ("Secret", "private", "admin"))


def test_changing_a_review_corrects_the_same_event(forge, gateway):
    for status in ("approved", "rejected", "pending"):
        review(forge, status)
    events = gateway.events()
    assert len({e["id"] for e in events}) == 1
    assert [(e["revision"], e["feedback"]["verdict"]) for e in events] == [(1, "approved"), (2, "rejected"), (3, "neutral")]


def test_an_asset_imported_again_is_not_mistaken_for_the_deleted_one(forge, gateway):
    review(forge, "approved")
    with forge.app.state.db.session() as db:
        db.delete(db.query(AssetVersion).filter_by(asset_id="ast_1").one())
        db.flush()
        db.add(AssetVersion(asset_id="ast_1", version=1, engine="Hunyuan3D 2", triangle_count=900, manifest={}))
        db.commit()
    review(forge, "rejected")
    first, second = gateway.events()
    assert first["id"] != second["id"] and second["revision"] == 1


def test_only_review_changes_are_sent(forge, gateway):
    assert forge.patch("/api/v1/assets/ast_1", json={"favorite": True}).status_code == 200
    review(forge, "approved")
    review(forge, "approved")
    assert len(gateway.events()) == 1


def test_reviews_and_pages_work_while_the_gateway_is_down(forge, gateway):
    def down(request):
        raise httpx.ConnectError("down")

    gateway.reply = down
    review(forge, "rejected")
    assert forge.get("/api/v1/assets/ast_1/experience").json() == {"enabled": True, "items": []}


def test_experience_about_similar_assets(forge, gateway):
    gateway.reply = lambda request: httpx.Response(200, json={"items": [{"level": "candidate", "summary": "Em 12 decisões: 9 aprovadas"}]})
    assert forge.get("/api/v1/assets/ast_1/experience").json()["items"] == [{"summary": "Em 12 decisões: 9 aprovadas", "confirmed": False}]
    asked = json.loads(gateway.requests[0].content)
    assert (asked["query"], asked["networks"]) == ("building hunyuan3d-2", ["net-1"])


@pytest.mark.parametrize("forge", [{**GATEWAY, "memory_network": ""}, {"memory_network": "net-1"}], indirect=True)
def test_off_without_a_network_or_a_gateway(forge, gateway):
    review(forge, "approved")
    assert forge.get("/api/v1/assets/ast_1/experience").json() == {"enabled": False, "items": []}
    assert gateway.requests == []