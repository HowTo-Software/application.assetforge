# 5. Hank Assets

**Hank Assets** (`/hank`, formerly "Shipments"; `/shipments` redirects) is the bulk path from reference images to 3D models.
Technical details and limits of the upload/import code are also in the historical `docs/SHIPMENTS.md`.

## Workflow

```
drop images and/or archives ──▶ chunked upload ──▶ safe import ──▶ grouping into assets ──▶ vision AI reads each asset
        ──▶ review (subject, description, engine) ──▶ enqueue ──▶ one reconstruction job per asset ──▶ Library
```

1. **Drop files.** Loose images are packed in the browser into an uncompressed zip; archives go as they are.
   Accepted by content, not extension: `.zip`, `.tar`, `.tar.gz`/`.tgz`, `.tar.bz2`, `.tar.xz`. `.7z` and `.rar` are refused with a clear message.
2. **Choose the vision AI** that reads the images (list from `GET /shipments/vision`: the gateway models the AssetForge key may call, the `assetforge-vision` alias first as the default; models the gateway marks as text-only are greyed out).
3. **Upload.** The file is sliced into 8 MiB parts, four sent in parallel, each with a SHA-256; an interrupted upload resumes where it
   stopped. Limit: 5 GB per file (`ASSETFORGE_MAX_ARCHIVE_GB`), no limit on the number of files.
4. **Import.** Nothing is extracted to disk. Each image is read in memory and validated (PNG/JPEG/WEBP, 64–4096 px, up to 10 MB), then
   re-encoded as PNG without metadata. Defences: path traversal, absolute paths, symlinks, encrypted members, zip bombs (item and
   uncompressed-byte limits), lying headers, junk files (`__MACOSX`, `.DS_Store`, `Thumbs.db`).
5. **Grouping.** A name ending in a view (`van__front.jpg`, `front.png` inside `van/`) becomes one multi-view asset. A folder with
   no view names yields one asset per image. Identical front images are flagged as duplicates and skipped. Views: `front`, `right`,
   `back`, `three_quarter` (English and Portuguese aliases). An optional `manifest.csv` (`asset,category,engine,name`) can set
   name and engine per asset.
6. **Reading.** The vision service describes each asset: a free **subject** ("dog", "revolver", "motorbike"), a detailed
   **description** (colours, materials, parts) and a coarse tier. You can edit subject and description, or re-run the reading
   (`POST /shipments/{id}/reanalyze`).
7. **Review and enqueue.** Pick the polygon budget and the reconstruction engine
   for the whole shipment or per item, then enqueue. Each asset becomes one `experimental.reconstruct` job;
   the scheduler sends it to the best free machine.

## No fixed categories
You never choose "house / apartment / vehicle". The vision service answers open-ended (`task=identify`) and the system derives the
internal tier by itself. The contract value `category: "auto"` is the default everywhere. The tier only affects time and memory
estimates and the provisional engine suggestion of *auto* mode (buildings and props → TRELLIS.2; vehicles and NPCs → Pixal3D
single-view).

## Honest limits
* The 3D engines take **images only**; they receive no text. The description catalogues the asset and helps you pick an engine,
  but it does not change the geometry. Reading accuracy depends on the vision model (Qwen2.5-VL 7B on GPU measured about 81 % of
  structured fields on buildings).
* **Polygon budget.** Every model is delivered **light**: at most **10,000 triangles** by default (Low poly 3,000 · Mid poly 10,000 ·
  Detailed 30,000 · or "no reduction"), chosen per shipment in the *Polygons* selector. See [Engines and AI](06-engines-and-ai.md#polygon-budget-the-low-poly-stage).
  The engine's dense mesh is used only as the source the light model is baked from, and is not stored unless you ask for it.

## From the command line
```bash
ASSETFORGE_PASSWORD=... python scripts/upload_archive.py batch.zip --url http://server:8000 --name "Hank batch" --engine auto --enqueue
python scripts/upload_archive.py batch.zip --url ... --resume upl_xxxxxxxxxxxx     # resume an interrupted upload
```

## Working with many items
Items load one page at a time (**Show** 5, 10, 25, 50, 100 or All; 5 by default, remembered by the browser) in a **List** or a grid.
Tick items, or *Select this page* and then *Select all N in this tab*, and apply one action to all of them: **Read with AI** (the chosen
gateway vision model reads them again and fills in *what it is*; it never queues 3D jobs by itself), **Exclude**, **Include** or
**Delete** (their pictures go too, unless a 3D job still uses them). API: `GET /shipments/{id}?status=&q=&limit=&offset=` (with
`items_total`) and `POST /shipments/{id}/items/bulk {action, ids | all + status/q}`.

## Import from a NAS folder
An administrator connects the folder once, from a reviewed checkout on a PC (it asks for the sudo password and, for SMB, a NAS user):
```powershell
pwsh scripts/ops/add-nas-source.ps1 -App <host> -Share //<nas>/<share>[/<folder>] -Name <name>   # NFS: -Share <nas>:/<export>
```
The host mounts it read-only at `/mnt/assetforge-sources/<name>`, also after a restart, and it survives every deploy. Run it again to
change it, or with another name to add one more. When the NAS is off, only the import is unavailable; if it was off while the host
started, run `sudo mount -a` there afterwards. An install made with `docker-compose.yml` uses `scripts/ops/nas_source.sh` on the
host instead.

In Hank Assets → **Import from a NAS folder**, browse to a folder and import it, at any depth:
**every picture becomes its own Hank Assets item** (named after its top folder when it is the only picture there, else
`Folder - picture`; texture maps such as normal/roughness/albedo or anything under `textures/` are skipped), which the chosen gateway
model reads and the queue builds in 3D (tick "Queue everything when reading finishes" to queue them all); the finished meshes (`.glb`, `.gltf`, `.obj`, `.fbx`) go straight to the
**Library** (the same mesh in several formats: GLB, then glTF, FBX, OBJ), converted to GLB (OBJ/glTF with trimesh, FBX with assimp; the original FBX stays downloadable), tagged `imported`, with
the folder's picture as thumbnail. The source is never written to. Importing again skips unchanged meshes and adds a new version
when a file changed. API: `GET /shipments/sources`, `GET /shipments/sources/{name}?path=...`, `POST /shipments/from-folder`.

**The CPU workers do the conversions.** While an online CPU worker offers `import.mesh` (every worker from 0.6.0; FBX needs one with
assimp, `import.mesh-fbx`), the API only reads, hashes and compares each mesh, and queues the changed ones as `import.mesh` jobs, one batch per
import. The workers download each mesh with its textures through the API, convert and validate it, and the result becomes the Library
version, the same as a local import. The shipment shows how many meshes went to the workers, the jobs are in **Jobs**, and cancelling
the shipment cancels them. With no such worker online, or with `ASSETFORGE_IMPORT_OFFLOAD=off`, the API converts them itself, one at a time.
