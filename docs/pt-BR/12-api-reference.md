# Referência da API

Gerada a partir do código por `scripts/docs/generate_reference.py` (não edite à mão). A versão interativa é servida por todo servidor em execução em `/api/docs` (OpenAPI em `/api/openapi.json`). Todos os caminhos abaixo ficam sob `/api/v1`.

Acesso: **público** = sem login; **viewer / operator / admin** = papel mínimo do usuário logado (viewer ⊂ operator ⊂ admin); **worker** = credencial de worker (`Authorization: Bearer <token do worker>`); **token** = token de download de vida curta (`?token=`, emitido após o login) ou token de registro de uso único.


## ai

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `GET` | `/ai/models` | viewer | Chat models the AssetForge key may call |
| `GET` | `/ai/requests` | viewer | history |
| `GET` | `/ai/settings` | viewer | read settings |
| `GET` | `/ai/status` | viewer | Is the gateway connected and does it offer AssetForge's models? Its address is only shown to administrators |
| `GET` | `/ai/usage` | viewer | AssetForge's own requests and tokens, today (UTC) and in the last 7 days. Spending and limits are on the gateway |
| `POST` | `/ai/test` | admin | Ask the text model for one word (spends a few tokens) |
| `PUT` | `/ai/settings` | admin | write settings |

## assets

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `DELETE` | `/assets/{asset_id}` | operator | delete asset |
| `GET` | `/assets` | viewer | list assets |
| `GET` | `/assets/{asset_id}` | viewer | get asset |
| `GET` | `/assets/{asset_id}/experience` | viewer | What earlier reviews say about assets of this category made with this engine (Memória IA). Advice only |
| `GET` | `/assets/{asset_id}/files/{path:path}` | token | get file |
| `GET` | `/assets/{asset_id}/package` | token | get package |
| `PATCH` | `/assets/{asset_id}` | operator | patch asset |
| `POST` | `/assets/delete` | operator | Delete several assets at once (the Library's 'Apagar selecionados') |
| `POST` | `/assets/download` | viewer | ZIP with one folder per asset (full package contents, or just the GLB) |
| `POST` | `/assets/{asset_id}/versions/{version}/evaluate` | operator | evaluate |

## auth

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `GET` | `/auth/me` | viewer | me |
| `GET` | `/auth/users` | admin | list users |
| `POST` | `/auth/download-token` | viewer | Short-lived token for GET-only endpoints used where headers are impossible (<img>, WebGL loaders, SSE) |
| `POST` | `/auth/login` | público | login |
| `POST` | `/auth/users` | admin | create user |

## diagnostics

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `GET` | `/diagnostics/logs` | admin | Latest log lines of this API process, newest first. Secrets are already removed |
| `POST` | `/diagnostics/checks` | admin | Use every part of the server once; ``deep`` also asks the AI for two short answers |
| `PUT` | `/diagnostics/logs/verbose` | admin | Log everything for a number of minutes, then return to the configured level |

## queue

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `DELETE` | `/jobs/{job_id}` | operator | Delete one finished job (succeeded, failed or cancelled) from the queue history |
| `GET` | `/batches` | viewer | list batches |
| `GET` | `/batches/{batch_id}` | viewer | get batch |
| `GET` | `/engines` | viewer | engine catalog |
| `GET` | `/engines/recommend` | viewer | recommend engine |
| `GET` | `/jobs` | viewer | list jobs |
| `GET` | `/jobs/{job_id}` | viewer | get job |
| `GET` | `/jobs/{job_id}/logs` | viewer | job logs |
| `GET` | `/queue/state` | viewer | queue state |
| `PATCH` | `/jobs/{job_id}` | operator | patch job |
| `POST` | `/batches` | operator | post batch |
| `POST` | `/batches/{batch_id}/cancel` | operator | cancel batch |
| `POST` | `/batches/{batch_id}/retry-failed` | operator | retry failed |
| `POST` | `/jobs` | operator | post job |
| `POST` | `/jobs/delete` | operator | Delete finished jobs by id and/or by status (e.g. every failed and cancelled job). Active jobs are never touched |
| `POST` | `/jobs/{job_id}/cancel` | operator | post cancel |
| `POST` | `/jobs/{job_id}/retry` | operator | Re-run a finished job as a NEW job (history of the original is preserved). The asset id is kept, so a |
| `POST` | `/queue/pause` | operator | queue pause |
| `POST` | `/queue/resume` | operator | queue resume |
| `POST` | `/studio/text` | operator | post text reconstruction |

## references

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `GET` | `/references/{ref_id}` | token | get reference |
| `POST` | `/references` | operator | upload reference |
| `POST` | `/references/batch` | operator | upload reference batch |

## shipments

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `DELETE` | `/shipments/{shipment_id}` | operator | Delete a shipment: its items, the pictures nothing else uses and its uploaded archive. 3D jobs already finished and the |
| `GET` | `/shipments` | viewer | list shipments |
| `GET` | `/shipments/engines` | viewer | engines |
| `GET` | `/shipments/sources` | viewer | Read-only folders this server can import from (ASSETFORGE_IMPORT_SOURCES) |
| `GET` | `/shipments/sources/{source}` | viewer | Sub-folders of a source folder with how many images and meshes each one holds |
| `GET` | `/shipments/vision` | viewer | The gateway models that can read the images: the ones the AssetForge key lists, the default alias first |
| `GET` | `/shipments/{shipment_id}` | viewer | The shipment with one page of its items (filtered by status/category/text); ``items_total`` counts every match |
| `PATCH` | `/shipments/{shipment_id}` | operator | patch shipment |
| `PATCH` | `/shipments/{shipment_id}/items/{item_id}` | operator | patch item |
| `POST` | `/shipments` | operator | create shipment |
| `POST` | `/shipments/from-folder` | operator | A shipment from a source folder: images -> items, meshes -> Library. The source is only read |
| `POST` | `/shipments/{shipment_id}/cancel` | operator | cancel |
| `POST` | `/shipments/{shipment_id}/enqueue` | operator | enqueue |
| `POST` | `/shipments/{shipment_id}/items/assign` | operator | bulk assign |
| `POST` | `/shipments/{shipment_id}/items/bulk` | operator | Read with the AI again (fills "what it is"), exclude, include or delete many items at once |
| `POST` | `/shipments/{shipment_id}/reanalyze` | operator | Read the images again, optionally with another vision AI. Items edited by hand keep what the person wrote |
| `POST` | `/shipments/{shipment_id}/resume` | operator | resume |

## system

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `DELETE` | `/presets/{preset_id}` | operator | delete preset |
| `GET` | `/art-profiles` | viewer | list art profiles |
| `GET` | `/audit` | admin | audit log |
| `GET` | `/dashboard/summary` | viewer | dashboard |
| `GET` | `/events` | token | Server-Sent Events. Events are read from the database, so this works across API replicas |
| `GET` | `/generators` | viewer | generators |
| `GET` | `/health` | público | Liveness: the process answers |
| `GET` | `/health/ready` | público | Readiness: database reachable and storage writable |
| `GET` | `/models` | viewer | AI models installed on workers (reported through capabilities). Empty until Milestone 2 workers exist |
| `GET` | `/presets` | viewer | list presets |
| `POST` | `/art-profiles` | operator | save art profile |
| `POST` | `/plan` | viewer | Text description -> validated generator parameters (HTS AI Gateway if configured, deterministic rules otherwise) |
| `POST` | `/presets` | operator | save preset |

## uploads

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `DELETE` | `/uploads/{upload_id}` | operator | abort upload |
| `GET` | `/uploads/{upload_id}` | operator | get upload |
| `POST` | `/uploads` | operator | init upload |
| `POST` | `/uploads/{upload_id}/complete` | operator | complete upload |
| `PUT` | `/uploads/{upload_id}/chunks/{index}` | operator | put chunk |

## vision

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `GET` | `/vision/describe/{job_id}` | viewer | describe status |
| `GET` | `/vision/status` | viewer | Can images be read right now? |
| `POST` | `/vision/describe` | operator | describe |
| `POST` | `/vision/preview` | viewer | Validate an (edited) description and say which kit house it will be built on |

## worker-protocol

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `GET` | `/worker/jobs/{job_id}/input` | worker | The source mesh of an ``import.mesh`` job (read from the read-only import source) with its sidecar files and thumbnail candidates, |
| `GET` | `/worker/jobs/{job_id}/master` | worker | preparation master |
| `GET` | `/worker/references/{ref_id}` | worker | worker get reference |
| `POST` | `/worker/heartbeat` | worker | heartbeat |
| `POST` | `/worker/jobs/{job_id}/ai` | worker | worker ai |
| `POST` | `/worker/jobs/{job_id}/cancelled` | worker | cancelled |
| `POST` | `/worker/jobs/{job_id}/complete` | worker | Register the asset ONLY after every uploaded file has been re-hashed and the GLB re-parsed |
| `POST` | `/worker/jobs/{job_id}/events` | worker | post events |
| `POST` | `/worker/jobs/{job_id}/fail` | worker | fail |
| `POST` | `/worker/lease` | worker | lease |
| `POST` | `/worker/register` | token | register |
| `PUT` | `/worker/jobs/{job_id}/artifacts/{path:path}` | worker | upload artifact |

## workers

| Método | Caminho | Acesso | Resumo |
|---|---|---|---|
| `DELETE` | `/workers/{worker_id}` | admin | delete worker |
| `GET` | `/workers` | viewer | list workers |
| `GET` | `/workers/{worker_id}` | viewer | get worker |
| `PATCH` | `/workers/{worker_id}` | admin | patch worker |
| `POST` | `/workers/enrollment-tokens` | admin | The plaintext token is returned ONCE; only its hash is stored |
