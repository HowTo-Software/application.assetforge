"""The MCP server end to end: a real MCP client talks to the tools, which talk to a real AssetForge API (in-process)."""

import asyncio
import base64
import io
import json

import httpx
import pytest

pytest.importorskip("mcp")  # the MCP SDK is an optional dependency of the integration (requirements-mcp.txt)
from assetforge_mcp.__main__ import BearerAuth
from assetforge_mcp.client import AssetForgeError, Client
from assetforge_mcp.server import Config, build_server
from mcp.client import Client as McpClient
from PIL import Image

from conftest import ADMIN_PW

API = "/api/v1"


def _asset(client, admin, make_worker, job_body, tmp_path, name):
    w = make_worker()
    job = client.post(f"{API}/jobs", headers=admin, json=job_body(name, params={"category": "house", "seed": 1})).json()
    lease = w.lease()
    assert w.complete(lease, w.run_real_pipeline(lease, tmp_path / name)).status_code == 200
    return job["asset_id"]


def _tool(server, name, args):
    async def run():
        async with McpClient(server) as c:
            res = await c.call_tool(name, args)
            assert not res.is_error, res
            return res.structured_content if res.structured_content is not None else json.loads(res.content[0].text)
    return asyncio.run(run())


def _error(server, name, args) -> str:
    async def run():
        async with McpClient(server) as c:
            res = await c.call_tool(name, args)
            assert res.is_error
            return res.content[0].text
    return asyncio.run(run())


@pytest.fixture
def make_server(app, tmp_path):
    made = []

    def make(local=True, public_url=""):
        api = Client("http://assetforge.test", "admin", ADMIN_PW, public_url=public_url, transport=httpx.ASGITransport(app=app))
        made.append(api)
        return build_server(Config(url="http://assetforge.test", username="admin", password=ADMIN_PW, download_dir=tmp_path / "models", local=local), api)
    yield make


def test_tools_are_few_and_documented(make_server):
    async def run():
        async with McpClient(make_server()) as c:
            return [t.name for t in (await c.list_tools()).tools]
    names = asyncio.run(run())
    assert names == ["find_assets", "generate_3d", "generate_3d_batch", "job_status", "get_model", "queue", "cancel_job", "assetforge_status"]


def test_existing_model_is_found_and_saved_to_the_project_folder_once(client, admin, make_worker, job_body, tmp_path, make_server):
    asset = _asset(client, admin, make_worker, job_body, tmp_path, "Casa Azul")
    server = make_server()
    found = _tool(server, "find_assets", {"query": "azul"})
    assert found["items"][0]["asset_id"] == asset and found["items"][0]["triangles"] > 0
    got = _tool(server, "get_model", {"asset_id": asset})
    path = tmp_path / "models" / "casa-azul.glb"
    assert got["path"] == str(path.resolve()) and path.read_bytes()[:4] == b"glTF" and got["format"] == "glb" and got["size_mb"] >= 0
    path.write_bytes(path.read_bytes())
    assert _tool(server, "get_model", {"asset_id": asset})["cached"] is True  # already on disk with the right checksum: nothing downloaded


def test_remote_mode_returns_a_signed_url_and_never_a_local_path(client, admin, make_worker, job_body, tmp_path, make_server, app):
    asset = _asset(client, admin, make_worker, job_body, tmp_path, "Casa Remota")
    got = _tool(make_server(local=False, public_url="http://nas.lan:8000"), "get_model", {"asset_id": asset})
    assert got["download_url"].startswith("http://nas.lan:8000/api/v1/assets/")  # the agent's address, not the internal one
    assert "path" not in got and got["expires_in_seconds"] > 0 and "token=" in got["download_url"]

    async def fetch():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as http:
            return await http.get(got["download_url"].replace("http://nas.lan:8000", "http://assetforge.test"))
    assert asyncio.run(fetch()).content[:4] == b"glTF"


def test_generate_reuses_a_finished_model_instead_of_spending_gpu_time(client, admin, make_worker, job_body, tmp_path, make_server):
    _asset(client, admin, make_worker, job_body, tmp_path, "Casa Pronta")
    before = client.get(f"{API}/jobs", headers=admin).json()["total"]
    out = _tool(make_server(), "generate_3d", {"name": "casa pronta", "prompt": "uma casa"})
    assert out["reused"] and out["done"] and out["model"]["path"].endswith("casa-pronta.glb")
    assert client.get(f"{API}/jobs", headers=admin).json()["total"] == before  # no job was created


def test_generate_queues_once_shows_why_it_waits_and_dedupes_by_name(client, admin, make_server):
    server = make_server()
    first = _tool(server, "generate_3d", {"name": "Espada Longa", "prompt": "uma espada longa de aço com cabo de couro", "triangles": 3000})
    assert first["state"] in ("queued", "blocked") and not first["done"] and first["waiting_because"]
    jobs = client.get(f"{API}/jobs", headers=admin).json()
    recon = next(j for j in jobs["items"] if j["job_type"] == "experimental.reconstruct")
    detail = client.get(f"{API}/jobs/{recon['id']}", headers=admin).json()
    assert detail["params"]["polygon_budget"] == 3000 and "mcp" in detail["tags"]
    reference = client.get(f"{API}/jobs/{detail['params']['reference_job_id']}", headers=admin).json()  # text first becomes a reference image
    assert reference["job_type"] == "reference.generate" and reference["params"]["prompt"].startswith("uma espada")
    total = jobs["total"]
    again = _tool(server, "generate_3d", {"name": "espada longa", "prompt": "outra descrição", "wait_seconds": 1})
    assert again["job_id"] == first["job_id"] and again["reused"]
    assert client.get(f"{API}/jobs", headers=admin).json()["total"] == total  # asking twice did not queue twice
    q = _tool(server, "queue", {})
    assert any(j["job_id"] == first["job_id"] for j in q["jobs"])
    cancelled = _tool(server, "cancel_job", {"job_id": first["job_id"]})
    assert cancelled["cancelled"][0] == first["job_id"] and len(cancelled["cancelled"]) == 2  # the reconstruction and its reference-image job
    assert _tool(server, "queue", {})["jobs"] == []  # nothing is left spending the queue


def test_image_is_uploaded_as_a_reference(client, admin, make_server):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(buf, "PNG")
    out = _tool(make_server(local=False), "generate_3d", {"name": "Vaso Vermelho", "image": base64.b64encode(buf.getvalue()).decode() + "A" * 300})
    assert not out["done"]
    recon = next(j for j in client.get(f"{API}/jobs", headers=admin).json()["items"] if j["job_type"] == "experimental.reconstruct")
    params = client.get(f"{API}/jobs/{recon['id']}", headers=admin).json()["params"]
    assert params["references"]["front"].startswith("ref_") and "prompt" not in params


def test_bad_requests_are_explained(make_server):
    server = make_server()
    assert "200 a 2000000" in _error(server, "generate_3d", {"name": "x", "prompt": "uma coisa", "triangles": 100})
    assert "exatamente um" in _error(server, "generate_3d", {"name": "x"})
    assert "exatamente um" in _error(server, "generate_3d", {"name": "x", "prompt": "a", "image": "http://x"})
    assert "id invalido" in _error(server, "job_status", {"job_ids": ["../x\r"]})
    assert "caminhos locais" in _error(make_server(local=False), "generate_3d", {"name": "y", "image": "/etc/passwd"})


def test_status_reports_queue_and_gpu_workers(make_worker, make_server):
    make_worker(kind="nvidia", features=("engine.trellis2-gguf",), name="gpu-teste")
    s = _tool(make_server(), "assetforge_status", {})
    assert s["ok"] and s["queue_paused"] is False and s["gpu_workers"][0]["name"] == "gpu-teste"


def test_http_transport_requires_the_bearer_token():
    async def app(scope, receive, send):
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"mcp"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=BearerAuth(app, "t" * 32)), base_url="http://x") as http:
            return (await http.get("/mcp")).status_code, (await http.get("/mcp", headers={"Authorization": "Bearer wrong"})).status_code, \
                (await http.get("/mcp", headers={"Authorization": "Bearer " + "t" * 32})).text, (await http.get("/health")).json()
    assert asyncio.run(run()) == (401, 401, "mcp", {"status": "ok"})


def test_login_failure_is_readable(app):
    async def run():
        api = Client("http://assetforge.test", "admin", "wrong", transport=httpx.ASGITransport(app=app))
        with pytest.raises(AssetForgeError, match="login recusado"):
            await api.json("GET", "/queue/state")
    asyncio.run(run())
