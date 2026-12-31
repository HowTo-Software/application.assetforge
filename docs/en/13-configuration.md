# Configuration reference

Every setting is an environment variable with the prefix `ASSETFORGE_` (or a line in `.env`). Generated from `apps/api/assetforge_api/config.py` by `scripts/docs/generate_reference.py`; do not edit by hand.

| Variable | Type | Default | Meaning |
|---|---|---|---|
| `ASSETFORGE_ENV` | `str` | `"development"` | `development`, `production` or `test`. In `production` the server refuses to start without `SECRET_KEY`, and on the first start without `ADMIN_PASSWORD`. |
| `ASSETFORGE_LOG_LEVEL` | `str` | `Field(default="INFO", pattern="^(DEBUG\|INFO\|WARNING\|ERROR)$")` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. `DEBUG` also logs every request; an administrator can switch it on for a while on the Diagnostics page. |
| `ASSETFORGE_LOG_JSON` | `bool` | `False` | Log one JSON object per line instead of text. |
| `ASSETFORGE_DATABASE_URL` | `str` | `"sqlite:///./data/assetforge.sqlite3"` | SQLAlchemy URL. SQLite for development and tests; SQL Server (`mssql+pyodbc://`) for real use. |
| `ASSETFORGE_STORAGE_ROOT` | `Path` | `Path("./data/storage")` | Folder (or volume) where assets, references and uploads are stored. |
| `ASSETFORGE_DB_POOL_SIZE` | `int` | `Field(default=20, ge=1, le=200)` | SQL Server connections kept ready; ~10 polling workers + dashboards + uploads need more than the old 5 |
| `ASSETFORGE_DB_MAX_OVERFLOW` | `int` | `Field(default=20, ge=0, le=200)` | extra connections allowed during a burst |
| `ASSETFORGE_DB_POOL_TIMEOUT` | `int` | `Field(default=30, ge=1, le=300)` | seconds a request waits for a free connection before failing |
| `ASSETFORGE_SECRET_KEY` | `str` | (empty) | Signs the login tokens (JWT). Keep it private; changing it logs everyone out. 🔒 *secret* |
| `ASSETFORGE_ADMIN_USERNAME` | `str` | `"admin"` | User name of the first administrator, created at startup. |
| `ASSETFORGE_ADMIN_PASSWORD` | `str` | (empty) | Password of the first administrator (used only when the user does not exist yet). 🔒 *secret* |
| `ASSETFORGE_ACCESS_TOKEN_MINUTES` | `int` | `12 * 60` | Lifetime of a login token, in minutes. |
| `ASSETFORGE_DOWNLOAD_TOKEN_SECONDS` | `int` | `600` | Lifetime of the short-lived token used by `<img>`, downloads and the 3D viewer. |
| `ASSETFORGE_CORS_ORIGINS` | `str` | (empty) | Comma-separated origins allowed to call the API from another site. Empty = same origin only. |
| `ASSETFORGE_MAX_UPLOAD_MB` | `int` | `0` | Largest single file a worker may upload (for example `model.glb`). `0` (default) = no cap: the file is streamed to disk. Set a number only to protect a small disk; larger files are then refused with HTTP 413. Also bounds the total of one reference-image batch (256 MB when 0). |
| `ASSETFORGE_MAX_BATCH_JOBS` | `int` | `1000` | Largest number of jobs in one batch. |
| `ASSETFORGE_LEASE_SECONDS` | `int` | `60` | How long a worker owns a job without renewing it. |
| `ASSETFORGE_CANCEL_GRACE_SECONDS` | `int` | `300` | A running job asked to cancel that its worker has not stopped by then is closed by the server. |
| `ASSETFORGE_HEARTBEAT_SECONDS` | `int` | `10` | How often workers report in. |
| `ASSETFORGE_WORKER_OFFLINE_SECONDS` | `int` | `45` | A worker with no heartbeat for this long is shown as offline. |
| `ASSETFORGE_REAPER_INTERVAL_SECONDS` | `float` | `5.0` | How often expired leases are collected and their jobs re-queued. |
| `ASSETFORGE_RETRY_BACKOFF_SECONDS` | `int` | `10` | Base wait before a failed job is tried again (grows with each attempt). |
| `ASSETFORGE_DEFAULT_MAX_ATTEMPTS` | `int` | `3` | How many times a job is tried before it is marked as failed. |
| `ASSETFORGE_ENROLLMENT_TOKEN_HOURS` | `int` | `24` | Default validity of a one-time worker enrollment token. |
| `ASSETFORGE_LOGIN_MAX_FAILURES` | `int` | `8` | Failed logins allowed within 5 minutes for the same address and user name; after that the server answers HTTP 429 until the window passes. |
| `ASSETFORGE_CPU3D_CORES` | `int` | `12` | CPU cores reserved by the scheduler for each CPU image-to-3D job. |
| `ASSETFORGE_CPU3D_RAM_MB` | `int` | `16384` | RAM (MB) reserved for each CPU image-to-3D job. |
| `ASSETFORGE_AI_VRAM_MB` | `int` | `7000` | VRAM (MB) reserved for each generative (Intel/ComfyUI) job. |
| `ASSETFORGE_MAX_REFERENCE_MB` | `int` | `10` | Largest reference image accepted, in MB. |
| `ASSETFORGE_MAX_ARCHIVE_GB` | `float` | `5.0` | Largest archive accepted by Hank Assets, per file. |
| `ASSETFORGE_UPLOAD_CHUNK_MB` | `int` | `8` | Default part size offered to upload clients. |
| `ASSETFORGE_UPLOAD_MAX_CHUNK_MB` | `int` | `64` | Largest part the server accepts. |
| `ASSETFORGE_UPLOAD_SESSION_HOURS` | `int` | `72` | Incomplete uploads older than this are deleted. |
| `ASSETFORGE_IMPORT_MAX_FILES` | `int` | `100_000` | Largest number of members in one archive. |
| `ASSETFORGE_IMPORT_MAX_UNCOMPRESSED_GB` | `float` | `20.0` | Sum of declared sizes of an archive's members; guards against zip bombs. |
| `ASSETFORGE_IMPORT_WORKERS` | `int` | `1` | Threads that extract and validate archives inside the API process. |
| `ASSETFORGE_IMPORT_NICE` | `int` | `19` | Operating-system niceness of those threads (Linux). 19 = lowest priority. |
| `ASSETFORGE_IMPORT_SOURCES` | `str` | (empty) | Read-only folders to import from, `name=/path` comma separated (NAS folders, written by `scripts/ops/add-nas-source.ps1`); empty = off. |
| `ASSETFORGE_IMPORT_MAX_MESH_MB` | `int` | `1024` | Mesh files bigger than this in a source folder are skipped. |
| `ASSETFORGE_IMPORT_OFFLOAD` | `str` | `Field(default="auto", pattern="^(auto\|off)$")` | `auto`: folder-import meshes become `import.mesh` jobs for the CPU workers whenever one that offers it is online; `off`: always converted in the API process. |
| `ASSETFORGE_IMPORT_MIN_FREE_GB` | `float` | `10.0` | An import is refused when the storage disk would drop below this free space. |
| `ASSETFORGE_BOOTSTRAP_ENROLLMENT_TOKENS` | `str` | (empty) | Comma-separated one-time enrollment tokens created at startup, so single-machine installs need no manual step. 🔒 *secret* |
| `ASSETFORGE_GPU_MAX_PARALLEL` | `int` | `Field(default=4, ge=1, le=16)` | Most jobs that may run at once on ONE GPU worker. The memory admission and a throughput governor (it keeps the level only while measured jobs/hour rise) decide how many really run. |
| `ASSETFORGE_LLM_GATEWAY_URL` | `str` | (empty) | HTS AI Gateway URL (OpenAI protocol), e.g. `http://gateway-host:4000`. With the URL and the key, every AI consultation goes through it; it is the only AI path, so empty = AI off. |
| `ASSETFORGE_LLM_GATEWAY_KEY` | `str` | `Field(default="", repr=False)` | AssetForge's own key on the HTS AI Gateway. Secret: never commit it. 🔒 *secret* |
| `ASSETFORGE_LLM_GATEWAY_VISION_MODEL` | `str` | `"assetforge-vision"` | AssetForge's alias on the gateway for models that read images. |
| `ASSETFORGE_LLM_GATEWAY_TEXT_MODEL` | `str` | `"assetforge"` | AssetForge's alias on the gateway for text models. |
| `ASSETFORGE_LLM_GATEWAY_TIMEOUT_S` | `float` | `Field(default=300.0, ge=5.0, le=900.0)` | Time limit of one gateway call, in seconds. |
| `ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS` | `int` | `Field(default=3072, ge=0, le=32768)` | Tokens added to every answer budget because reasoning models think before answering. |
| `ASSETFORGE_MEMORY_NETWORK` | `str` | (empty) | Memória IA network where reviews become experience about similar assets, through the gateway above and with its key. Empty = off. |
| `ASSETFORGE_DASHBOARD_DIR` | `Path / None` | `Field(default=None, description="Serve a built dashboard from this folder")` | Folder with the built dashboard that the API serves. Empty = API only. |
