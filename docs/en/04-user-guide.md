# 4. User guide

The dashboard has six sections in the left menu. The interface is Portuguese by default and has an English mode.

| Menu | Route | Purpose |
|---|---|---|
| Overview | `/dashboard` | Health of the system: workers online, queue, recent jobs and assets. |
| 3D Reconstruction | `/engines` | The Engine Lab: run one reconstruction by hand, with full control. |
| Hank Assets | `/hank` | Bulk upload and automatic 3D generation. See [Hank Assets](05-hank-assets.md). |
| Asset preparation | `/prepare` | Cleanup, LODs, collisions, bake and export of an existing asset. |
| Library | `/library` | Every produced asset with a 3D viewer. |
| Infrastructure | `/infra` | Workers, queue, batches and AI settings (also reachable at `/workers`, `/queue`, `/batch`, `/ai`). |

## Signing in
Use the admin account configured at installation. Repeated wrong passwords from the same user and address are throttled for five
minutes (HTTP 429). Roles limit what each account can do (see [Security](09-security.md)).

## 3D Reconstruction (Engine Lab)
1. Pick an engine (TRELLIS.2 GGUF, Pixal3D single-view, Pixal3D multi-view, Pixal3D Python) and a resolution it supports.
2. Provide the reference image(s): one front view, or up to four views (front, right, back, three-quarter) for multi-view engines.
   Alternatively write a prompt and let the text-to-reference step create the image first.
3. Choose the machine(s) allowed to run it, then submit. The page shows stage-by-stage progress.
4. Leave *category* on **auto**: it is inferred from the prompt or the reading of the image; you never have to pick "building" or "vehicle".

## Asset preparation
Select an asset from the Library and choose the steps: cleanup, LODs (sized by on-screen size), collision shapes, texture bake and
the export formats (GLB always; BLEND/FBX need Blender). The result is a new version of the same asset, never an overwrite.

## Library
Each asset shows a colour thumbnail, a Three.js viewer, its versions, manifest, validation report and downloads. You can edit
the subject and description, and delete an asset you no longer need.

## Infrastructure
* **Workers**: online/offline state, kind (`cpu`, `intel`, `hybrid`, `nvidia`), reserved cores/RAM/VRAM (editable), last telemetry,
  pause/drain, and token registration.
* **Queue**: every job with status, attempts, machine, and cancel/retry.
* **Batch**: groups of jobs generated together.
* **AI**: settings for the local vision and language services.

## Tips
* A job marked *failed* keeps its error message and log; read it before retrying.
* Heavy engines serialise per machine: several queued jobs on one GPU simply wait their turn.
* The thumbnail is a preview. The downloadable GLB is the real deliverable.
