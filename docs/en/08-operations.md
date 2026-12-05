# 8. Operations

## Daily checks
* **Overview** page: workers online, queue depth, recent failures.
* **Infrastructure → Workers**: last heartbeat and telemetry (free RAM/VRAM, temperature). A worker silent for longer than its
  lease is treated as gone; its job is re-queued.
* `GET /health` (see the [API reference](12-api-reference.md)) for liveness.

## Backup and restore
```bash
./scripts/backup.sh [--with-models]      # database, assets, worker state, a copy of .env  → backups/<date-time>/ (mode 700)
./scripts/restore.sh backups/<date-time> # DESTRUCTIVE: replaces the database and assets (asks for confirmation)
```
Model weights are excluded by default (tens of GB, re-downloadable with SHA-256). The backup contains secrets: protect it.
`restore.sh` verifies `SHA256SUMS` first and, with an external database, restores only into the dedicated AssetForge database.

## Worker lifecycle
* Register, rotate and revoke tokens in the dashboard. Only a hash is stored server-side; a lost token must be replaced.
* **Pause/drain** a worker to stop new leases while the running job finishes.
* After a machine is reinstalled, redeploy the worker container and weights and re-register; old jobs of that worker expire and retry.

## Queue handling
* A failed job keeps its error and log. Retry from the queue page, or fix the cause first (see [Troubleshooting](11-troubleshooting.md)).
* `max_attempts` and backoff bound automatic retries; a cancelled job stops at the next stage boundary.
* Reconstruction jobs serialise per GPU. Do not raise concurrency beyond the VRAM the reservation allows.

## Storage
Assets live under `assets/<id>/v<n>/`. Upload sessions that never complete are removed after 72 h. Monitor free disk: imports check
`ASSETFORGE_IMPORT_MIN_FREE_GB` (default 10), and engine outputs can be hundreds of MB each when decimation is off.

## Logging and diagnostics
`docker logs <container>` for each service. Job logs and stage events are in the dashboard. The audit log records sign-ins and
administrative actions. For hardware questions, `scripts/diagnose_hardware.py` collects a report.

## Maintenance windows
Workers honour their time windows and CPU limits only when *starting* work. To take a machine down, drain it, wait for the running
job, then stop the container. Never `docker compose down` a project you did not create on a shared host.
