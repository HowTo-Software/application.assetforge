# 14 · MCP: request 3D models from Claude, Codex and other AIs

> 🌐 English · [Português (pt-BR)](../pt-BR/14-mcp.md)

The MCP server (`integrations/mcp`) lets an AI agent (Claude Code, Codex, Cursor, any MCP client) **request 3D models from your AssetForge** and **receive the finished file** to use in the project. Generation runs on your GPUs, so it spends no 3D-model API credits; the agent spends a few tokens to ask and to receive the file path.

## How it saves credits and tokens
1. **Reuse before generating.** `find_assets` searches the Library. Asking again for the same `name` returns the finished model (or the job already queued) instead of generating another.
2. **Small answers.** Every tool returns only the essentials (id, state, triangles, path). The `.glb` **never passes through the model's context**: it goes to disk or to a link.
3. **One call waits.** `generate_3d(wait_seconds=...)` and `job_status(wait_seconds=...)` wait inside the call (up to 900 s) and send progress; the agent does not need to poll.
4. **Batch.** `generate_3d_batch` queues up to 20 items in one call.
5. **Best engine automatically.** The server picks the engine and the machine (4090 or Spark) with the same recommendation as the dashboard; the agent only says what and how many triangles.

## Tools
| Tool | Purpose |
|---|---|
| `find_assets(query)` | Search the Library by name/id/category. Use before generating. |
| `generate_3d(name, prompt \| image, triangles=10000, category, wait_seconds, machines, texture_size=2048, normal_map=true, keep_master=false)` | Generate **one** textured model from text or an image. `triangles`: 3000 low poly, 10000 mid poly, up to 2000000 (100000+ = high quality); `texture_size` 512–8192; `keep_master` also keeps the dense mesh; `0` = the engine's raw mesh. |
| `generate_3d_batch(items, triangles, wait_seconds)` | Several models in one call. |
| `job_status(job_ids, wait_seconds)` | State/progress; with `wait_seconds` it waits for completion. Carries `waiting_because` while queued (another job, machine disabled, not enough memory...). |
| `get_model(asset_id)` | Deliver an existing model (file or link). |
| `queue()` | Running and queued jobs, with the reason for any wait. |
| `cancel_job(job_id)` | Cancel (also cancels the reference image of a text request when nobody else uses it). |
| `assetforge_status()` | Is the API up? queue paused? which GPUs are online. |

## How the model reaches the agent
* **Local mode (stdio):** the server runs on your machine, started by the agent, and **saves the `.glb` in the project folder** (`./assetforge-models/<name>.glb`, or `ASSETFORGE_MCP_DOWNLOAD_DIR`). The answer carries `path`. If the same file is already there it is not downloaded again (`cached`).
* **Remote mode (HTTP):** one shared server, protected by a token. The answer carries `download_url`, a signed link that expires (10 min) for the agent to fetch with `curl`. Reference images come in as a URL or base64.

## Production (the 206)
The `assetforge-mcp` container (port `8765`, 0.25 CPU, 256 MB) runs next to the API using `deployment/Dockerfile.mcp` and `deployment/docker-compose.mcp.yml`:
* its own **operator** user (`mcp-agent`): it can generate and cancel, not delete assets or administer;
* `ASSETFORGE_MCP_TOKEN` (24+ characters): required on every request (`Authorization: Bearer ...`);
* `ASSETFORGE_MCP_PUBLIC_URL`: how the agent reaches the API in download links (e.g. `http://API_IP:8000`).
Secrets live in a `600` file outside Git. The MCP address is `http://<206-ip>:8765/mcp` (`/health` is open for the container healthcheck).

## Connecting the agent
**Claude Code (remote, the 206):**
```
claude mcp add --transport http --scope user assetforge http://<206-ip>:8765/mcp --header "Authorization: Bearer <TOKEN>"
```
**Claude Code (local, saves the model in the project folder):**
```
claude mcp add --scope user assetforge -e ASSETFORGE_URL=http://<206-ip>:8000 -e ASSETFORGE_USERNAME=mcp-agent -e ASSETFORGE_PASSWORD=<PASSWORD> -- python -m assetforge_mcp
```
(install first: `pip install mcp httpx` and keep `integrations/mcp` on `PYTHONPATH`, or `pip install ./integrations/mcp`.)

**Codex** (`~/.codex/config.toml`):
```toml
[mcp_servers.assetforge]
url = "http://<206-ip>:8765/mcp"
bearer_token_env_var = "ASSETFORGE_MCP_TOKEN"
```
Then ask: *"make a low-poly wooden chest (3000 triangles) and use it in the project"*. The agent calls `find_assets`, `generate_3d` and receives the `.glb` path.

## Limits and care
* The token grants model generation on your infrastructure: treat it as a password and keep it out of repositories (the repository is public).
* If the GPU workers are **disabled** in the dashboard (Infrastructure), the request queues and waits: `waiting_because` shows "disabled".
* Reference images: up to 10 MB. Text prompt: up to 1600 characters, one object per request.
* Tests: `tests/integration/test_mcp_server.py` (a real MCP client against the API).
