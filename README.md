# AssetForge

**English** · [Português](README.pt-BR.md)

A **self-hosted, distributed 3D asset factory** for games. Give it reference images (or a prompt) and it produces game-ready 3D models
(GLB, optional BLEND/FBX, LODs, thumbnails, manifest and validation report), catalogues them in a library and spreads the work across
your own machines. No paid cloud service.

- **Hank Assets** — drop images or zips in bulk; a local vision AI names and describes each subject (open vocabulary: dog, revolver,
  motorbike…); one 3D model per asset is queued.
- **3D Reconstruction** — image-to-3D with TRELLIS.2 and Pixal3D on NVIDIA GPUs; text-to-reference with Z-Image-Turbo.
- **Procedural generators**, **asset preparation** (cleanup, LODs, collisions, bake, export) and a versioned **library** with a 3D viewer.
- **Distributed pull queue** with leases, retries and admission control by hardware telemetry.

## Documentation

Full documentation in two languages: **[English](docs/en/README.md)** · **[Português (pt-BR)](docs/pt-BR/README.md)**

Start with [Getting started](docs/en/03-getting-started.md), then the [User guide](docs/en/04-user-guide.md) and
[Hank Assets](docs/en/05-hank-assets.md). Operators: [Machines and deployment](docs/en/07-machines-and-deployment.md),
[Operations](docs/en/08-operations.md), [Security](docs/en/09-security.md). Integrators: [API reference](docs/en/12-api-reference.md).

## Quick start (development, no Docker, no GPU)

```bash
git clone https://github.com/HowTo-Software/assetforge.git && cd assetforge
python -m venv .venv && .venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
cd apps/dashboard && npm ci && npm run build && cd ../..
BLENDER_BIN=/path/to/blender python tests/e2e/stack.py --port 8130      # API + dashboard + worker, temporary database
# open http://127.0.0.1:8130 (the admin password is printed in the console)
```

Tests: `pytest`, and `cd apps/dashboard && npm test && npx playwright test`.

## Repository layout

```
apps/api               FastAPI API + scheduler
apps/dashboard         React + TypeScript + Vite + Three.js
workers/cpu            worker agent (cpu / intel / hybrid / nvidia)
generators/            procedural, vision (VLM service), intel_ai, trellis2, mesh, image, animation
pipeline/              optimization, validation, export
packages/asset-contract  Pydantic contract shared by API and workers
deployment · scripts · tests · docs
```

## Honesty policy
Nothing is simulated: a feature is described as working only after a real run, and limits are documented as limits. The files directly
under `docs/` are a historical engineering log; `docs/en` and `docs/pt-BR` are the current documentation.

## Licence and third-party models
Models used by the engines (TRELLIS.2, Pixal3D, Z-Image-Turbo, Qwen2.5-VL, …) have their own licences; see
[Engines and AI](docs/en/06-engines-and-ai.md#licences). Blender is used as an external executable.
