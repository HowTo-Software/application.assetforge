# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **AI agent (Blender)**, job type `agent.object`: the gateway's model writes a Blender script from a picture, and a CPU worker builds it, renders it and
  sends it back for correction; a cut-out picture is then projected onto it. Needs no GPU. Also as the 3D AI of a shipment. The scripts run in a kernel sandbox without network or secrets.
- The Library shows the rounds of an AI agent: score, problems and renders.
- The AI agent cuts parts straight out of the outline of the picture (`cut()`), and stops when the measured outline is good: closer models in a fraction of
  the time.
- NAS folders for the production release: `scripts/ops/add-nas-source.ps1` mounts one read-only on the host (SMB or NFS) and it stays
  connected after every deploy. **`release/compose.yml` changed:** run it, or `setup.ps1`, before approving the next deploy.

### Changed
- Hank Assets always shows **Import from a NAS folder**: with none connected it says how to connect one, and a NAS that is not mounted
  is shown as unavailable instead of as an empty folder.

### Removed
- The RTX 4090 / DGX Spark choice in Hank Assets and 3D Reconstruction: the best free machine takes each job. API clients can still
  send `machines`.

### Fixed
- AI agent: a model with a double face was delivered in plain colours, without its picture, and the log gave a wrong reason.
- Every AI agent job failed at the end: the API refused the script that the worker kept with the asset. It is in `agent/script.json` now.
- NAS import: files left under the mount point of a NAS that is not mounted were offered as if they were on the NAS.
- NAS import: a page opened while the NAS was off stayed disabled until it was reloaded.
- Two runs of `add-nas-source.ps1` at the same time could delete each other's files on the host.
- Passwords, keys and tokens inside JSON or a printed dict stayed readable in the logs and in Diagnostics, also when
  the secret contains quotes and the JSON was quoted again.
- Image readings and imports lost the request ID in their log lines.
- The check *jobs with a compatible worker* ignored the chosen machine and the pinned worker.
- On a slow computer, deleting the asset that was open still asked for it again.
- On a phone, the menu did not open when the sidebar had been hidden on a wide screen.

## [0.5.0] - 2026-12-30

### Changed
- **Breaking:** the AI is reached through one HTS AI Gateway connection, set with `ASSETFORGE_LLM_GATEWAY_URL` and
  `ASSETFORGE_LLM_GATEWAY_KEY`. Keys, limits, budgets and fallbacks belong to the gateway. When it refuses, AI jobs are postponed.
- The dashboard has the HTS AI look: grouped menu, light and dark themes, a phone layout, **Ctrl+K** search and its own dialogs. The page
  *Cloud AI* is now **HTS AI Gateway** (`/gateway`; `/ai` and `/infra` redirect). Pages load on demand: the first download went from 1,076 kB
  to 304 kB.
- The import pipeline, the library and Hank Assets were split into smaller modules.

### Added
- **Diagnostics** (administrators): a named check of every part of the server, the server logs, this browser's requests, a report to download
  and verbose logs for a limited time without a restart.
- Every answer has an `X-Request-ID`, which is in every log line of that request and in the error shown to the person.
- The API and the workers log in one format (`ASSETFORGE_LOG_LEVEL`, `ASSETFORGE_LOG_JSON`), with keys, passwords and tokens removed.
- `npm run check:functions` uses every function of the dashboard in a real browser and gives each one a named result. CI runs it.
- A test that fails when a text of the dashboard or a server check has no English translation.

### Removed
- **Breaking:** the AI key pool and its endpoints (`/ai/keys*`, `POST /ai/models`). `GET /ai/models` and `POST /ai/test` are new. An existing
  `ai_keys` table is left alone and no longer read; it can be dropped.
- The `cryptography` dependency and `scripts/ai/compare_building_providers.py`.

### Fixed
- The reason of a gateway failure never reached the log.
- Hank Assets put the 12-hour session token in the address of its pictures; it uses the short-lived download token now.
- Every open Overview tab made the server measure the whole asset store every 5 seconds.
- Deleting the asset that was open asked for it again and failed; a deleted shipment stayed on screen, and opening another one showed the
  previous one for a moment.
- Engine, machine and polygon choices in Hank Assets went back to the old value until the server answered.
- The queue showed broken pictures for jobs whose model had been deleted.
- Controls without a name for screen readers, untranslated texts, and numbers in the wrong format in English.

## Before 0.5.0

### Changed
- **Breaking:** the database is Microsoft SQL Server (2022 or newer) and PostgreSQL is no longer supported; there is no data migration.
  `ASSETFORGE_DATABASE_URL` takes `mssql+pyodbc://…`, and `scripts/db/create_assetforge_db.sql` creates the database. SQLite stays for
  development and tests. The `standalone` profile and `scripts/backup_db_to_volume.sh` are gone: the SQL Server's own backups cover it.

### Added
- Memória IA through the AI gateway: approving or rejecting an asset becomes experience, and the asset page shows what earlier reviews say
  about the same category and engine. Only category, engine and numbers are sent. Off until `ASSETFORGE_MEMORY_NETWORK` is set.
- Releases from GitHub Actions: tests on SQLite and SQL Server, images built on the self-hosted runner, approval, then a deploy with
  a database backup, health checks and automatic return to the previous release (`deployment/release/`, `.github/workflows/deploy.yml`).

### Added
- Folder imports use the CPU workers: while one that offers `import.mesh` is online, the API only hashes and compares each mesh and
  queues the changed ones as `import.mesh` jobs (one batch per import, cancelled with the shipment). Workers download the mesh and
  its textures through `GET /worker/jobs/{id}/input`, convert and validate it with the same code as the API
  (`assetforge_export/mesh_import.py`), and the normal completion path adds the Library version. FBX needs a worker with assimp
  (`import.mesh-fbx`, now in the worker images and fetched by `install_native_worker.sh`). `ASSETFORGE_IMPORT_OFFLOAD=off` keeps the
  old in-process conversion, which is also the fallback when no such worker is online. Worker 0.6.0.

### Changed
- `install_native_worker.sh` now works on hosts without Blender's X11/GL libraries and without sudo: missing ones are fetched
  with `apt-get download` into the worker's prefix (`syslibs`, on the unit's `LD_LIBRARY_PATH`), and linger is enabled when allowed.
  Used for `.208` (`hts-malamio-cpu`) and `.209` (`htsmalaio-cpu`).
- Worker 0.5.0: the lease loop starts the next job as soon as a slot frees (it used to wait up to a poll interval), result files
  upload four at a time with the SHA-256 the job already computed (no second read), the `ASSETFORGE_WORKER_YIELD_TO` process scan
  is skipped while every slot is busy, and httpx no longer logs every lease poll.
- Workers report their version in heartbeats, so the panel shows the running version after an upgrade (it kept the one from
  the first registration).

### Fixed
- Scheduler: a worker no longer misses compatible jobs queued behind more than 200 jobs it cannot take; jobs pinned elsewhere
  or whose asset is already running are filtered in SQL and the rest of the queue is read page by page.

### Added
- `scripts/ops/deploy_worker.sh` + `deployment/Dockerfile.worker-update`: updates running worker containers (CPU or NVIDIA engine,
  Compose or plain `docker run`) to new worker code with a thin image, a "worker up" check and automatic rollback.
- `scripts/ops/install_native_worker.sh`: installs a CPU worker without Docker or sudo (uv Python 3.12, verified Blender 4.5.17,
  optional gltfpack/instant-meshes) as a low-priority systemd user service; used for the `.207` image laptop (`llm-images-cpu`).
- Hank Assets: items in pages (5/10/25/50/100/All, default 5) with search on the server, checkboxes and bulk *Read with AI*
  (fills in *what it is*), *Exclude*, *Include* and *Delete*, for the selection or every item of the tab.
- Hank Assets: a **List** view of the items (table with thumbnails, the default) next to the grid; the grid no longer lets tall
  pictures stretch and overlap the cards.
- Delete finished jobs (one by one or *Clear failures and cancelled*) and Hank Assets shipments; Library models stay. A cancel the
  worker does not acknowledge within `ASSETFORGE_CANCEL_GRACE_SECONDS` (300) is closed by the server.
- Hank Assets → **Import from a NAS folder**: a read-only source folder (`ASSETFORGE_IMPORT_SOURCES`, mounted by
  `scripts/ops/nas_source.sh`) imports each sub-folder as one item: images → Hank Assets, `.glb/.gltf/.obj/.fbx` meshes → Library
  (converted to GLB; FBX with assimp, now in the central image). Re-imports skip unchanged meshes.
  Every picture (texture maps excluded) becomes its own Hank Assets item and can be queued for 3D on its own.
- Assets on a NAS: `deployment/docker-compose.nas.yml` (API-only external CIFS volume) and `scripts/ops/nas_storage.sh`, which moves
  a running node's assets onto the share with automatic fallback and schedules nightly `scripts/backup_db_to_volume.sh` dumps.
- `scripts/ops/retire_user.sh`: moves a retired login's folders, containers and keys to another user and removes it.
- `scripts/ops/deploy_api.sh` + `deployment/Dockerfile.central-update`: updates only the running API to new code with a thin image,
  a health and database-column check, and automatic rollback.

### Changed
- The dashboard uses the whole window: page width caps are gone and every card grid sizes its tiles from the window width
  (`--tile`, `--tile-sm` in `styles.css`), so tiles grow on large/4K screens and shrink on laptops, on every page.
- All AI now goes through the LiteLLM gateway (`ASSETFORGE_LLM_GATEWAY_URL` / `ASSETFORGE_LLM_GATEWAY_KEY`, aliases `assetforge-vision` and `assetforge`).
  Without it the AI features are off and the text planner uses its rules.
- Cloud AI panel: keys are LiteLLM gateway keys (gateway URL + key); per-key limits default to 0 (the gateway enforces its own). A 429 or a
  spent LiteLLM budget cools the key and fails over to the next one.
- `backup.sh` / `restore.sh` use the volume the API really mounts at `/data/storage` (local or NAS).
- Hosts .206 and .203 are reached as `htsadmin`; the `afforge` login is retired.
- Hank Assets: "AI that reads the images" lists the LiteLLM models the AssetForge key may call (default `assetforge-vision`); a shipment
  stores the model name (`vision`) instead of a vision-service index, and an unknown model is refused with 422.
- Hank Assets shows the LiteLLM model next to the render machine on each shipment, and "Read by <model>" on each item.

### Removed
- Direct Gemini and Grok providers (and the `google-genai` dependency), free-only mode and "allow paid usage". Old Gemini/Grok keys stay in the
  database but are listed as "removed provider" and never used; queued agent jobs with a `provider` parameter still load.
- Local vision services in the API (`ASSETFORGE_VLM_URL`, `ASSETFORGE_VLM_TOKEN`), the `vlm` compose service, `docker-compose.gpu.yml` and
  `tasks.sh up` / `gpu_box.sh up`. The Qwen2.5-VL benchmark tooling remains for offline measurements.
- The Ollama text planner (`ASSETFORGE_LLM_URL`, `ASSETFORGE_LLM_MODEL`) and `ASSETFORGE_LLM_GATEWAY_ONLY`.
- `scripts/ai/gemini_compare.py` was renamed to `scripts/ai/ai_compare.py` and uses the gateway.

### Added
- Initial documentation scaffolding.

### Changed
- _Nothing yet._

### Deprecated
- _Nothing yet._

### Removed
- _Nothing yet._

### Fixed
- _Nothing yet._

### Security
- _Nothing yet._

## [0.1.0] - 2026-11-26

### Added
- Project bootstrapped.

[Unreleased]: https://github.com/HowTo-Software/application.assetforge/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/HowTo-Software/application.assetforge/releases/tag/v0.1.0
