# 8. Operations

## Daily checks
* **Overview** page: workers online, queue depth, recent failures.
* **Workers** page: last heartbeat and telemetry (free RAM/VRAM, temperature). A worker silent for longer than its
  lease is treated as gone; its job is re-queued.
* `GET /health` (see the [API reference](12-api-reference.md)) for liveness.

## Backup and restore
```bash
./scripts/backup.sh [--with-models]      # assets, worker state, a copy of .env; the database on its server  → backups/<date-time>/ (mode 700)
./scripts/restore.sh backups/<date-time> # DESTRUCTIVE: replaces the assets (asks for confirmation)
```
Model weights are excluded by default (tens of GB, re-downloadable with SHA-256). The backup contains secrets: protect it.
`restore.sh` verifies `SHA256SUMS` first. The database is not in that folder: `backup.sh` writes `AssetForge_predeploy.bak` in the SQL Server's
own backup folder, and a database administrator restores it (or one of the server's regular backups) before `restore.sh` runs.

## Worker lifecycle
* Register, rotate and revoke tokens in the dashboard. Only a hash is stored server-side; a lost token must be replaced.
* **Pause/drain** a worker to stop new leases while the running job finishes.
* After a machine is reinstalled, redeploy the worker container and weights and re-register; old jobs of that worker expire and retry.

## Queue handling
* A failed job keeps its error and log. Retry from the queue page, or fix the cause first (see [Troubleshooting](11-troubleshooting.md)).
* `max_attempts` and backoff bound automatic retries; a cancelled job stops at the next stage boundary.
* **Delete** finished jobs from the history (trash icon, or *Clear failures and cancelled* / the current status filter); active jobs
  must be cancelled first, and Library models they produced stay. A running job whose worker does not stop within
  `ASSETFORGE_CANCEL_GRACE_SECONDS` (300) of *Cancel* is closed by the server; the worker's late result is refused.
* Hank Assets shipments can be deleted (after cancelling their 3D jobs): items and unused pictures go, Library models stay.
* Reconstruction jobs serialise per GPU. Do not raise concurrency beyond the VRAM the reservation allows.

## Storage
Assets live under `assets/<id>/v<n>/`. Upload sessions that never complete are removed after 72 h. Monitor free disk: imports check
`ASSETFORGE_IMPORT_MIN_FREE_GB` (default 10), and engine outputs can be hundreds of MB each when decimation is off.

### Assets on a NAS
The API can keep its assets on an SMB/CIFS share (`deployment/docker-compose.nas.yml`). Only the API mounts it: if the NAS is
down, only the API stops. `scripts/ops/nas_storage.sh plan|apply //<nas>/<share>/<folder>` does the move on a running node: it
creates `<folder>/assets` and `<folder>/backups` and the volumes `assetforge-nas-assets` / `assetforge-nas-backups` (the SMB
password stays in the volume options, never in `.env`). It stops only the API, copies and compares the assets, and restarts the API
on the NAS, falling back to the untouched local volume on any failure. `backup.sh` and `restore.sh` follow whichever volume the API really mounts.

## Logging and diagnostics
**Diagnostics** (administrators only) is the first place to look:

* **Functions** uses every part of the server once and gives each one a named result with its time and, on failure, the reason: login, dashboard
  files, database (read, write, schema), storage, queue (recovery, dispatch, leases, jobs no worker can take), workers, gateway, Memória IA,
  generator and imports. *Include AI answers* also asks the gateway for one text and one image answer, which spends a few tokens. The same check is
  `POST /diagnostics/checks`, and the result can be downloaded as a report.
* **Server logs** shows the latest 2,000 lines of the API process, with a filter by level and text.
* **This browser** lists the latest 300 requests of the open tab, with status, time and request ID.

Every answer carries an `X-Request-ID`, error messages in the dashboard show it, and every log line caused by that request has it: search the server
logs for the ID to find the cause. A caller may send its own `X-Request-ID`.

`ASSETFORGE_LOG_LEVEL` sets the normal level of the API and the workers, and `ASSETFORGE_LOG_JSON=true` prints one JSON object per line. **Verbose logging for
30 min** on the Diagnostics page switches the API to `DEBUG` without a restart and goes back by itself (`PUT /diagnostics/logs/verbose` takes up to 240 minutes). Keys, passwords and tokens are
removed from every line, and query strings are never logged.

`docker logs <container>` has the same lines for each service. Job logs and stage events are in the dashboard. The audit log records sign-ins and
administrative actions. For hardware questions, `scripts/diagnose_hardware.py` collects a report.

## Maintenance windows
Workers honour their time windows and CPU limits only when *starting* work. To take a machine down, drain it, wait for the running
job, then stop the container. Never `docker compose down` a project you did not create on a shared host.
