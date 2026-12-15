"""The MCP tools. Built to spend little of the caller's credits: reuse before generating, compact answers, one call that waits instead of polling,
and the model file goes to disk (stdio) or to a signed URL (remote) instead of through the model's context."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field

from .client import TERMINAL, AssetForgeError, Client

MAX_WAIT = 900
POLL_SECONDS = 3.0
INSTRUCTIONS = """AssetForge makes game-ready 3D models (GLB, textured, low-poly) on the user's own GPUs, so asking here costs no API credits.
Workflow that wastes the least:
1. find_assets first: reuse an existing model instead of generating a new one.
2. generate_3d with a stable `name`, a short concrete `prompt` (what it is, colours, style; one object) or an `image`.
   `triangles` is the polygon budget of the delivered model (default 10000; 3000 = low poly; 0 = raw engine mesh). The engine is chosen for you.
3. A model takes minutes (a queue may add more). Pass wait_seconds (up to 900) to wait inside the call, or call job_status(job_ids, wait_seconds=300)
   again until `done`. Do not poll in a loop of your own.
4. The result carries `path` (a .glb saved in the project folder) or `download_url` (remote server: fetch it with curl; it expires). Use the file; do not read it.
Generate several objects with ONE call to generate_3d_batch."""


@dataclass
class Config:
    url: str = "http://127.0.0.1:8000"
    public_url: str = ""  # how agents reach the API in download links (remote mode); empty = same as url
    username: str = "admin"
    password: str = ""
    download_dir: Path = field(default_factory=lambda: Path("assetforge-models"))
    local: bool = True  # stdio: the server runs on the agent's machine, so it can read images and save models there


class BatchItem(BaseModel):
    name: str = Field(min_length=1, max_length=120, description="Stable name; the same name is reused instead of regenerated")
    prompt: str | None = Field(default=None, max_length=1600)
    image: str | None = Field(default=None, description="http(s) URL, base64, or (stdio) a local path")
    triangles: int | None = Field(default=None, description="Override of the batch budget for this item")


def slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60] or "model"


def clean_id(value: str, prefix: str) -> str:
    """Ids often arrive with a trailing newline/CR (Windows scripts, copy-paste): strip it and reject anything that is not an id."""
    value = str(value).strip().strip("\"'")
    if not re.fullmatch(prefix + r"_[0-9a-f]{6,32}", value):
        raise AssetForgeError(f"id invalido: {value[:40]!r} (esperado {prefix}_...)")
    return value


def check_triangles(value: int) -> int:
    if value != 0 and not 200 <= value <= 2_000_000:
        raise AssetForgeError("triangles deve ser 0 (malha bruta do motor) ou de 200 a 2000000")
    return int(value)


def job_view(j: dict[str, Any]) -> dict[str, Any]:
    """The few fields an agent needs. Everything else stays in the dashboard."""
    out: dict[str, Any] = {"job_id": j["id"], "name": j["name"], "state": j["state"], "progress": round(float(j.get("progress") or 0) * 100)}
    if j.get("current_stage"):
        out["stage"] = j["current_stage"]
    if j.get("wait_reason"):
        out["waiting_because"] = j["wait_reason"]
    if j.get("eta_seconds"):
        out["eta_seconds"] = round(j["eta_seconds"])
    if j["status"] == "succeeded":
        out["asset_id"] = j["asset_id"]
    if j["status"] == "failed":
        out["error"] = str(j.get("error") or "falhou")[:300]
    out["done"] = j["status"] in TERMINAL
    return out


def build_server(cfg: Config, client: Client | None = None) -> MCPServer:
    api = client or Client(cfg.url, cfg.username, cfg.password, public_url=cfg.public_url)
    server = MCPServer("assetforge", title="AssetForge 3D", instructions=INSTRUCTIONS)

    # ------------------------------------------------------------------ helpers
    async def asset_result(asset_id: str, *, download: bool) -> dict[str, Any]:
        a = await api.json("GET", f"/assets/{asset_id}")
        model = next((f for f in a.get("files", []) if f["name"] == "model.glb"), None)
        if model is None:
            raise AssetForgeError(f"o ativo {asset_id} não tem model.glb")
        out: dict[str, Any] = {"asset_id": asset_id, "name": a["name"], "format": "glb", "triangles": a["triangle_count"],
                               "size_mb": round(model["size"] / 1_048_576, 1), "sha256": model["sha256"]}
        if a.get("dimensions_m"):
            out["dimensions_m"] = a["dimensions_m"]
        if not download:
            return out
        if cfg.local:
            dest = (cfg.download_dir / f"{slug(a['name'])}.glb").expanduser().resolve()
            if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == model["sha256"]:
                out["cached"] = True  # already on disk: nothing is downloaded again
            else:
                if dest.exists():  # another model with the same name: keep both
                    dest = dest.with_name(f"{slug(a['name'])}-{asset_id}.glb")
                size, digest = await api.download(asset_id, "model.glb", dest, version=a.get("current_version"))
                if digest != model["sha256"]:
                    dest.unlink(missing_ok=True)
                    raise AssetForgeError("o arquivo baixado não confere com o checksum do AssetForge")
            out["path"] = str(dest)
        else:
            out["download_url"], out["expires_in_seconds"] = await api.download_url(asset_id, "model.glb", a.get("current_version"))
        return out

    async def pick_engine(mode: str, category: str, machines: list[str]) -> str:
        q = {"mode": mode, "category": "prop" if category == "auto" else category, "resolution": 1024}
        if machines:
            q["machines"] = ",".join(machines)
        try:
            rec = await api.json("GET", "/engines/recommend", params=q)
        except AssetForgeError:
            rec = {}
        return rec.get("engine") or "trellis2-gguf"

    async def existing_work(name: str) -> dict[str, Any] | None:
        """A finished asset or an active job with this exact name: asking twice must not cost twice."""
        key = name.casefold()
        assets = await api.json("GET", "/assets", params={"q": name, "limit": 20})
        for a in assets["items"]:
            if a["name"].casefold() == key and a["triangle_count"] > 0 and a["validation_passed"]:
                return {"asset": a}
        for status in ("running", "queued"):
            jobs = await api.json("GET", "/jobs", params={"status": status, "q": name, "limit": 20})
            for j in jobs["items"]:
                if j["name"].casefold() == key and j["job_type"] == "experimental.reconstruct":
                    return {"job": j}
        return None

    async def wait_for(job_ids: list[str], seconds: int, ctx: Context | None) -> list[dict[str, Any]]:
        deadline = time.monotonic() + min(max(seconds, 0), MAX_WAIT)
        while True:
            jobs = [await api.json("GET", f"/jobs/{jid}") for jid in job_ids]
            if all(j["status"] in TERMINAL for j in jobs) or time.monotonic() >= deadline:
                return jobs
            if ctx is not None:  # keeps the client's tool-call timeout from firing during a long wait
                try:
                    await ctx.report_progress(sum(j["progress"] for j in jobs) / len(jobs), 1.0, "; ".join(f"{j['name']}: {j['state']}" for j in jobs)[:200])
                except Exception:  # noqa: BLE001 - progress is best effort
                    pass
            await asyncio.sleep(POLL_SECONDS)

    async def finish(job: dict[str, Any], download: bool) -> dict[str, Any]:
        view = job_view(job)
        if job["status"] == "succeeded" and download:
            try:
                view["model"] = await asset_result(job["asset_id"], download=True)
            except AssetForgeError as exc:
                view["model_error"] = str(exc)
        return view

    async def create(name: str, prompt: str | None, image: str | None, triangles: int, category: str, seed: int, machines: list[str],
                     priority: int, quality: dict[str, Any] | None = None) -> dict[str, Any]:
        if bool(prompt) == bool(image):
            raise AssetForgeError("informe exatamente um entre `prompt` (texto) e `image` (imagem de referência)")
        triangles = check_triangles(triangles)
        base = {"name": name, "job_type": "experimental.reconstruct", "priority": priority, "machines": machines, "tags": ["mcp"]}
        params: dict[str, Any] = {"category": category, "resolution": 1024, "seed": seed, "polygon_budget": triangles, **(quality or {})}
        if prompt:
            params.update(engine=await pick_engine("text", category, machines), references={}, prompt=prompt.strip())
            return await api.json("POST", "/studio/text", json={**base, "params": params})
        ref = await api.upload_reference(image or "", allow_local_files=cfg.local)
        params.update(engine=await pick_engine("image", category, machines), references={"front": ref})
        return await api.json("POST", "/jobs", json={**base, "params": params})

    async def generate(name: str, prompt: str | None, image: str | None, triangles: int, category: str, seed: int, wait_seconds: int,
                       machines: list[str], reuse: bool, priority: int, ctx: Context | None,
                       quality: dict[str, Any] | None = None) -> dict[str, Any]:
        found = await existing_work(name) if reuse else None
        if found and "asset" in found:
            return {"state": "succeeded", "done": True, "reused": True, "model": await asset_result(found["asset"]["id"], download=True)}
        job = found["job"] if found else await create(name, prompt, image, triangles, category, seed, machines, priority, quality)
        if wait_seconds > 0:
            job = (await wait_for([job["id"]], wait_seconds, ctx))[0]
        out = await finish(job, download=True)
        if found:
            out["reused"] = True
        return out

    # ------------------------------------------------------------------ tools
    @server.tool()
    async def find_assets(query: str, limit: int = 10) -> dict[str, Any]:
        """Search the library by name/id/category BEFORE generating: reusing a model costs nothing. Returns asset_id, name, triangles, category."""
        r = await api.json("GET", "/assets", params={"q": query, "limit": max(1, min(limit, 30))})
        return {"total": r["total"], "items": [{"asset_id": a["id"], "name": a["name"], "category": a["category"], "triangles": a["triangle_count"],
                                                 "ok": a["validation_passed"]} for a in r["items"]]}

    @server.tool()
    async def generate_3d(name: str, prompt: str | None = None, image: str | None = None, triangles: int = 10000, category: str = "auto",
                          seed: int = 1, wait_seconds: int = 0, machines: list[str] | None = None, reuse: bool = True, priority: int = 0,
                          texture_size: int = 2048, normal_map: bool = True, keep_master: bool = False,
                          ctx: Context | None = None) -> dict[str, Any]:
        """Generate ONE textured low-poly 3D model (GLB) from a text `prompt` or a reference `image` (URL, base64, or a local path in stdio mode).

        name: stable name of the asset (an existing model or active job with the same name is reused, not regenerated).
        triangles: polygon budget of the delivered model: 3000 low poly, 10000 mid poly (default), up to 2000000 (100000+ = high quality); 0 keeps the engine's dense mesh.
        category: auto | prop | vehicle | npc | building. wait_seconds: wait up to this long (max 900) for the result inside this call.
        texture_size: texture of the delivered model, 512/1024/2048/4096/8192 (default 2048). normal_map: bake the detail of the dense mesh into a normal map (default true).
        keep_master: also keep the dense engine mesh as a second file in the library (large).
        machines: restrict to ["4090"] and/or ["spark"]. Returns the result (with `path` or `download_url`) when done, else the job to follow."""
        if texture_size not in (512, 1024, 2048, 4096, 8192):
            raise AssetForgeError("texture_size deve ser 512, 1024, 2048, 4096 ou 8192")
        quality = {"lowpoly_texture_size": texture_size, "bake_normals": normal_map, "keep_master": keep_master}
        return await generate(name, prompt, image, triangles, category, seed, wait_seconds, machines or [], reuse, priority, ctx, quality)

    @server.tool()
    async def generate_3d_batch(items: list[BatchItem], triangles: int = 10000, category: str = "auto", wait_seconds: int = 0,
                                machines: list[str] | None = None, ctx: Context | None = None) -> dict[str, Any]:
        """Queue several models with ONE call (up to 20). Each item has name and a prompt or image; `triangles` is the default budget.
        Models already in the library are returned as ready. Follow the rest with job_status(job_ids)."""
        if not 1 <= len(items) <= 20:
            raise AssetForgeError("envie de 1 a 20 itens")
        views: list[dict[str, Any]] = []
        pending: dict[str, dict[str, Any]] = {}
        for it in items:
            found = await existing_work(it.name)
            if found and "asset" in found:
                views.append({"name": it.name, "state": "succeeded", "done": True, "reused": True, "model": await asset_result(found["asset"]["id"], download=True)})
                continue
            job = found["job"] if found else await create(it.name, it.prompt, it.image, check_triangles(it.triangles if it.triangles is not None else triangles),
                                                          category, 1, machines or [], 0)
            pending[job["id"]] = job
        if pending and wait_seconds > 0:
            for job in await wait_for(list(pending), wait_seconds, ctx):
                pending[job["id"]] = job
        for job in pending.values():
            views.append(await finish(job, download=True))
        return {"jobs": views, "all_done": all(v["done"] for v in views), "pending_job_ids": [v["job_id"] for v in views if not v["done"]]}

    @server.tool()
    async def job_status(job_ids: list[str], wait_seconds: int = 0, ctx: Context | None = None) -> dict[str, Any]:
        """Status of one or more jobs; with wait_seconds (max 900) it waits until they finish. Succeeded jobs include the model (path or download_url).
        `waiting_because` says why a queued job has not started (for example another job running or a machine without free memory)."""
        if not 1 <= len(job_ids) <= 20:
            raise AssetForgeError("informe de 1 a 20 job_ids")
        jobs = await wait_for([clean_id(j, "job") for j in job_ids], wait_seconds, ctx)
        views = [await finish(j, download=True) for j in jobs]
        return {"jobs": views, "all_done": all(v["done"] for v in views)}

    @server.tool()
    async def get_model(asset_id: str, download: bool = True) -> dict[str, Any]:
        """Get an existing model: saves its model.glb in the project folder (stdio) or returns a short-lived download_url (remote server)."""
        return await asset_result(clean_id(asset_id, "ast"), download=download)

    @server.tool()
    async def queue() -> dict[str, Any]:
        """Running and queued jobs, with why each queued one is waiting. Small: use it to explain a delay, not to poll."""
        out = []
        for status in ("running", "queued"):
            r = await api.json("GET", "/jobs", params={"status": status, "limit": 15})
            out += [job_view(j) for j in r["items"]]
        return {"jobs": out}

    @server.tool()
    async def cancel_job(job_id: str) -> dict[str, Any]:
        """Cancel a queued or running job (stops spending the user's GPU time). A text request also queued its reference-image job: it is cancelled
        too, unless another waiting job still needs it."""
        job_id = clean_id(job_id, "job")
        job = await api.json("POST", f"/jobs/{job_id}/cancel")
        cancelled = [job_id]
        for dep in (await api.json("GET", f"/jobs/{job_id}")).get("depends_on", []):
            ref = await api.json("GET", f"/jobs/{dep}")
            if ref["job_type"] != "reference.generate" or ref["status"] != "queued":
                continue
            queued = (await api.json("GET", "/jobs", params={"status": "queued", "limit": 200}))["items"]
            if any(dep in j.get("depends_on", []) and j["id"] != job_id for j in queued):
                continue  # shared with another request
            await api.json("POST", f"/jobs/{dep}/cancel")
            cancelled.append(dep)
        return {"cancelled": cancelled, "state": job["state"]}

    @server.tool()
    async def assetforge_status() -> dict[str, Any]:
        """Is AssetForge up, is the queue paused, and which GPU machines are online."""
        state = await api.json("GET", "/queue/state")
        workers = await api.json("GET", "/workers")
        gpus = [{"name": w["name"], "online": bool(w.get("online")), "state": w.get("state"), "machine": w.get("machine")} for w in workers if w.get("kind") == "nvidia"]
        return {"ok": True, "queue_paused": state["paused"], "jobs": state["counts"], "gpu_workers": gpus, "mode": "stdio" if cfg.local else "remote"}

    return server
