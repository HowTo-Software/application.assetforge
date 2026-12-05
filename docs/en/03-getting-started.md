# 3. Getting started

## Option A — try it locally (no Docker, no GPU)

Requirements: Python 3.11+, Node.js 20+, optionally Blender 4.5 LTS (needed for BLEND/FBX and Cycles thumbnails).

```bash
git clone https://github.com/HowTo-Software/assetforge.git
cd assetforge
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip
cd apps/dashboard && npm ci && npm run build && cd ../..
BLENDER_BIN=/path/to/blender python tests/e2e/stack.py --port 8130   # API + dashboard + one worker, temporary database
```

Open `http://127.0.0.1:8130`. The generated admin password is printed in the console. Without Blender the built-in engine still exports
GLB and a software-rendered thumbnail; `.blend` and `.fbx` are **refused** (never faked) when Blender is missing.

This mode covers the procedural generators, the queue, the library and the dashboard. It does **not** run the AI engines: those need
NVIDIA GPUs (see [Machines and deployment](07-machines-and-deployment.md)).

## Option B — a real installation

1. **Central node** (API, dashboard, scheduler, database, vision service). Docker Compose files live in `deployment/`;
   `scripts/install_single_node.sh standalone` (local PostgreSQL) or `external-db` brings it up. Set at least `ENV=production`,
   `SECRET_KEY` and `ADMIN_PASSWORD` (see [Configuration](13-configuration.md)); production refuses to start without them.
2. **Worker machines.** Register a worker in the dashboard (Infrastructure → Workers) to receive its token, then start the worker
   container on that machine with the token. NVIDIA engine workers use `deployment/docker-compose.engines.yml`.
3. **Model weights.** The engines need their weights on the GPU machine (mounted read-only into the worker). Checksums are verified
   at setup. See [Engines and AI](06-engines-and-ai.md).
4. **First job.** Open **Hank Assets**, drop an image, wait for the reading and enqueue it. A coloured thumbnail and a GLB in the
   Library mean the chain works end to end.

## Where things are

| You want to… | Go to |
|---|---|
| Use the dashboard | [User guide](04-user-guide.md) |
| Send many images | [Hank Assets](05-hank-assets.md) |
| Add a machine | [Machines and deployment](07-machines-and-deployment.md) |
| Call the API from a script | [API reference](12-api-reference.md), `scripts/upload_archive.py` |
| Change the code | [Development](10-development.md) |
