# 7. Machines and deployment

AssetForge is a set of Docker containers. The reference deployment has three roles; one physical machine can hold several.

| Role | Runs | Hardware |
|---|---|---|
| **Central node** | API + dashboard + scheduler, the CPU vision service (fallback) | Any Linux box with Docker. No GPU required. |
| **NVIDIA engine worker** | Reconstruction engines (TRELLIS.2 / Pixal3D) and the GPU vision service | NVIDIA GPU with 24 GB or more (reference: an RTX 4090 box and a DGX Spark). |
| **Other workers** (optional) | CPU / Intel workers for procedural, preparation and Blender stages | Any Linux machine with spare cores. |

> Concrete addresses, credentials and the per-machine rules of the reference installation are operational data and are deliberately
> **not** in this public repository.

## Compose files (`deployment/`)

| File | Brings up |
|---|---|
| `docker-compose.yml` (+ `single-node.env.example`) | Single-node install: API, dashboard, scheduler, workers. The database is an existing SQL Server. |
| `release/compose.yml` | The production release installed by GitHub Actions (below). |
| `docker-compose.central.yml` | The central node only. |
| `docker-compose.engines.yml` | The NVIDIA engine worker (`nvidia` service) and the Python Pixal3D worker (profile `pixal3d-python`). |
| `docker-compose.text-reference.yml` | The Z-Image text→reference worker. |
| `docker-compose.worker-cpu.yml`, `docker-compose.worker-intel.yml` | CPU and Intel workers. |

## Database
SQL Server 2022 or newer, with a database and login of its own (`scripts/db/create_assetforge_db.sql`). The API refuses a database
without a case-sensitive collation and READ_COMMITTED_SNAPSHOT. PostgreSQL is no longer supported. SQLite is for development and tests.

## Releases from GitHub
Every push to `master` runs `.github/workflows/deploy.yml`: tests (SQLite and SQL Server) → images built on the self-hosted
`build-node` runner and published to GHCR → approval in the `production` environment → the host upgrades itself. The deploy key can
only ask the host for `deploy` or `rollback`. The host backs up the database first, waits for the health checks and returns to the
previous release if they fail. *Run workflow* with **rollback** goes back one release; the database keeps its newer schema.

One-time setup, from a reviewed checkout on an administrator's PC (it asks for the sudo passwords and deploys nothing):
```powershell
pwsh deployment/release/setup.ps1 -App <host> -Database <host> -Builder <host> -Proxy <host> -SqlCert <pinned certificate on the App host>
```
Settings and secrets are generated in `/etc/assetforge/deploy.env` on the host, including the first admin password. When
`assetforge-deploy` or `release/compose.yml` changes, the deploy stops until `setup.ps1` is run again. Connecting a NAS folder
([Hank Assets](05-hank-assets.md#import-from-a-nas-folder)) installs those two files too.

## Adding a GPU machine
1. Install the NVIDIA driver, Docker and the NVIDIA container toolkit. Verify `docker run --gpus all … nvidia-smi`.
2. Clone the repository and build the engine image (`Dockerfile.pixal3d-cuda`), then the worker image (`Dockerfile.engine-worker`).
3. Put the model weights in a directory and mount it read-only at `/models`. Verify the SHA-256 of every file.
4. In the dashboard register a worker to obtain its token and write it, with the API URL, to the worker's env file (`.env.engine-worker`).
5. Start the worker. The reference command is:
   ```bash
   docker run -d --name assetforge-4090-worker --restart unless-stopped --init \
     --gpus all --ipc host --ulimit stack=-1 --cap-drop ALL --security-opt no-new-privileges:true \
     --env-file .env.engine-worker -v assetforge-4090-state:/state -v ~/assetforge-models:/models:ro \
     assetforge-engine-worker:local
   ```
6. Confirm in **Workers** that the worker is online with the right machine and VRAM, then run a one-image job.

## Machine choice and limits
API clients may restrict a job to `machines` (the dashboard does not: the best free machine takes it);
the scheduler only offers a job to a worker whose machine (from telemetry or name) is allowed. Every
worker declares reserved cores, RAM and VRAM, time windows and a "yield to" process list; the scheduler admits a job only when
there is headroom. Treat shared machines accordingly: set conservative reservations and windows for hosts that also run other services.

## Low-impact deployment ("thin overlay")
On a central node with a strict CPU budget, do not rebuild the large images there. Build the dashboard `dist` on a workstation and
create a **thin image**: `FROM` the existing image, `COPY` the new code. Bring it up with a compose override file; the rollback is
to recompose without the override. Keep the previous image tag until the new one is verified.
From Windows, `scripts\ops\deploy-api.ps1` sends the committed master and runs it. `scripts/ops/deploy_api.sh plan|apply <source-dir>` does exactly that for the API: `deployment/Dockerfile.central-update` builds on
top of the running image (only the dashboard build and missing pip packages cost CPU), `api-image.override.yml` selects it, only the
API is recreated, and it must be healthy with every database column the new code expects, otherwise the previous image comes back.

## Updating
`git pull`, then rebuild or overlay the affected images, restart only those services and check the dashboard. `scripts/update.sh`
does a backup first and rebuilds the single-node project. Read the changelog first: the database schema is created with
`create_all` (no migrations tool yet), so schema changes may need manual steps.
