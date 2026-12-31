# 2. Architecture

```
 Browser ──HTTP/SSE──▶  API (FastAPI) ──SQL──▶ SQL Server (SQLite in dev/tests)
 AI agent ─HTTP────▶     │  scheduler + reaper (inside the API process)
                         │  HTS AI Gateway client: reads images, plans, reviews
                         │  storage: assets/<id>/v<n>/…  (local disk or volume)
        ▲ lease / heartbeat / events / upload (HTTP, one token per worker)
        │
 Workers (cpu · intel · hybrid · nvidia) — each job runs as an isolated subprocess
        │
        └── engine containers (TRELLIS.2 / Pixal3D, CUDA) — image → 3D
```

## Components

| Path | Role |
|---|---|
| `apps/api` | FastAPI app, scheduler, reaper, storage, auth, SSE. Routers: `assets`, `jobs`, `workers`, `uploads`, `shipments`, `references`, `vision`, `ai`, `diagnostics`, `auth`, `system`. `ai/` is the one connection to the HTS AI Gateway. |
| `apps/dashboard` | React + TypeScript + Vite + Three.js. Pages are listed in `src/nav.ts`; the HTS AI colours are in `src/styles/tokens.css`. |
| `workers/cpu` | The worker agent (`assetforge_worker`): policy gate, resource reservation, job runner, NVIDIA engine job (`engine_job.py`), preview renderer. |
| `generators/*` | `procedural` (buildings, textures, planner), `vision` (answer schemas; local VLM for benchmarks), `intel_ai` (ComfyUI provider, disabled by default), `trellis2`, `mesh`, `image`, `animation`. |
| `pipeline/*` | `optimization`, `validation`, `export` (GLB engine, Blender scripts). |
| `packages/asset-contract` | Pydantic contract shared by API and workers: job parameters, manifest, budgets, engine catalogue. |
| `deployment`, `scripts`, `tests` | Dockerfiles and compose files, operational scripts, the test suite. |

## Job types

| `job_type` | Purpose |
|---|---|
| `experimental.reconstruct` | Image → 3D with a reconstruction engine (the Hank Assets queue produces these). |
| `reference.generate` | Text → reference image (Z-Image-Turbo). |
| `asset.prepare` | Cleanup, LODs, collisions, bake and export of an existing asset. |
| `ai.text_to_3d`, `ai.image_to_3d` | Intel/ComfyUI provider (disabled by default). |
| procedural | Deterministic building generation. |

## Key decisions

**Database-backed pull queue (no Celery/Redis).** Workers *pull* jobs under a lease. Routing by capability and resources is a SQL
query, all state is durable, and there is one service fewer to run. The claim is atomic (`UPDATE … WHERE status='queued'`, one winner).
Each lease has an opaque token; events, uploads and completion require it (zombie workers get HTTP 409). A lease that stops
heartbeating becomes an `abandoned` attempt and is re-queued with backoff until `max_attempts`.

**Real progress.** A worker sends a weighted stage plan; the server advances progress only when a stage really finishes. An ETA is
shown only after at least three real runs of the same kind.

**"Done" means files.** `POST /worker/jobs/{id}/complete` recomputes SHA-256 and size of each uploaded file, requires `model.glb`,
`thumbnail.png`, `manifest.json`, `validation.json`, re-parses the GLB and checks the manifest against the lease. Only then is the
asset version registered. The operation is idempotent.

**Real-time updates via SSE** reading the `events` table, so several API replicas work. The browser receives a short-lived download
token (EventSource, `<img>` and WebGL cannot send headers) valid for GET requests only.

**Coexistence.** A worker only *starts* a job inside its time window, with host CPU below the limit and none of the "yield to"
processes running; it runs at reduced priority; Docker enforces hard limits. Running jobs are never killed by the gate.

**Machine choice.** Each reconstruction job may list `machines` (for example the RTX 4090 box and/or the DGX Spark). The scheduler
matches it with the machine a worker reports through its `engine_gpu` telemetry or name.

**Open-vocabulary identification.** The vision model on the gateway answers `task=identify` with a free subject name (English and Portuguese). The
coarse tier (`tier_of` / `infer_tier`) is derived internally; the contract field `category: "auto"` means "nobody has to choose".

**Preview rendering.** Thumbnails are rendered by the worker from the GLB: a vertex splat for very dense meshes, otherwise random
surface-point sampling with the UV texture lookup, depth-sorted z-buffer and hole filling — so the thumbnail is coloured, not grey.

Design history (ADRs, measurements) lives in the historical `docs/ARCHITECTURE.md`.
