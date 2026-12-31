# 4. User guide

The left menu has three groups. The interface follows the language of the browser (Portuguese or English) until you choose one, and has a light and
a dark theme. **Ctrl+K** opens a search over every page and action.

| Group | Menu | Route | Purpose |
|---|---|---|---|
| Create | 3D reconstruction | `/engines` | The Engine Lab: run one reconstruction by hand, with full control. |
| Create | Hank Assets | `/hank` | Bulk upload and automatic 3D generation. See [Hank Assets](05-hank-assets.md). |
| Create | Procedural generator | `/generator` | Buildings from parameters, no AI needed. |
| Create | Batches | `/batch` | Groups of jobs generated together. |
| Production | Overview | `/dashboard` | Health of the system: workers online, queue, recent jobs and assets. |
| Production | Queue | `/queue` | Every job with status, attempts and machine. |
| Production | Library | `/library` | Every produced asset with a 3D viewer. |
| Production | Asset preparation | `/prepare` | Cleanup, LODs, collisions, bake and export of an existing asset. |
| Server | Workers | `/workers` | The machines that run jobs. |
| Server | HTS AI Gateway | `/gateway` | The AI connection, the models in use, requests and tokens. |
| Server | Diagnostics | `/diagnostics` | Function check, server logs and this browser's requests. Administrators only. |

## Signing in
Use the admin account configured at installation. Repeated wrong passwords from the same user and address are throttled for five
minutes (HTTP 429). Roles limit what each account can do (see [Security](09-security.md)).

## 3D Reconstruction (Engine Lab)
1. Pick an engine (TRELLIS.2 GGUF, Pixal3D single-view, Pixal3D multi-view, Pixal3D Python) and a resolution it supports.
2. Provide the reference image(s): one front view, or up to four views (front, right, back, three-quarter) for multi-view engines.
   Alternatively write a prompt and let the text-to-reference step create the image first.
3. Submit. The best free machine takes it (*Advanced settings* can pin one worker), and the page shows stage-by-stage progress.
4. Leave *category* on **auto**: it is inferred from the prompt or the reading of the image; you never have to pick "building" or "vehicle".

## Asset preparation
Select an asset from the Library and choose the steps: cleanup, LODs (sized by on-screen size), collision shapes, texture bake and
the export formats (GLB always; BLEND/FBX need Blender). The result is a new version of the same asset, never an overwrite.

## Library
Each asset shows a colour thumbnail, a Three.js viewer, its versions, manifest, validation report and downloads. You can edit
the subject and description, and delete an asset you no longer need.

## Production and server pages
* **Workers**: online/offline state, kind (`cpu`, `intel`, `hybrid`, `nvidia`), reserved cores/RAM/VRAM (editable), last telemetry,
  pause/drain, and token registration.
* **Queue**: every job with status, attempts, machine, and cancel/retry.
* **HTS AI Gateway**: whether the server's one AI connection answers, the models it offers, AssetForge's own requests and tokens, and the
  defaults of the review. The connection itself is set in the server's environment ([Engines and AI](06-engines-and-ai.md)).
* **Diagnostics**: see [Operations](08-operations.md#logging-and-diagnostics).

## Tips
* A job marked *failed* keeps its error message and log; read it before retrying.
* Heavy engines serialise per machine: several queued jobs on one GPU simply wait their turn.
* The thumbnail is a preview. The downloadable GLB is the real deliverable.
