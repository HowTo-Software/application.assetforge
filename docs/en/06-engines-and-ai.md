# 6. Engines and AI

## Reconstruction engines (image → 3D)

| Engine id | Name | Inputs | Resolutions | Notes |
|---|---|---|---|---|
| `trellis2-gguf` | TRELLIS.2 GGUF | front | 512 / 1024 / 1536 | Quantised C++/CUDA build (`pixal3d.cpp`, GGML). Good default for buildings and props. |
| `pixal3d-sv` | Pixal3D single-view | front | 1024 | Better silhouettes for vehicles and characters in the provisional advice. |
| `pixal3d-mv` | Pixal3D multi-view | front, right, back, three-quarter (all four required) | 1024 / 1536 | Most faithful when you have all views. |
| `pixal3d-python` | Pixal3D Python | four views | 1024 / 1536 | Reference Python implementation; runs offline in its own container. |

All engines need an NVIDIA GPU. Measurements (time, memory, quality) from the experiments are kept in the historical
`docs/TRELLIS2_INTEGRATION.md` and `docs/HANDOFF.md`. In *auto* mode the choice follows a **provisional** table taken from three
reviews of sample results — it is advice, not a measured ranking.

### Output
A job produces `model.glb`, `thumbnail.png`, `manifest.json` and `validation.json`, plus (optionally) `master.glb`. `model.glb` is the
**light, game-ready model** described below; its triangle count, deviation from the master and timings are recorded in
`manifest.json` → `generation_params.low_poly`. Other options: resolution, seed, texture size of the engine atlas and `skip_decimation`
(debug only: keeps the engine's full-resolution mesh, which can have 8 M+ faces).

### Polygon budget: the low-poly stage
The engines produce very dense meshes (hundreds of thousands to millions of triangles). A game needs roughly a hundred times less
and it still has to be recognisable, so after the engine finishes the worker runs a **low-poly stage** (`pipeline/optimization/assetforge_optimization/lowpoly.py`; no Blender, no GPU):

1. **Sample the master surface** (millions of points with position, smooth normal and colour read from the master texture).
2. **Quadric edge-collapse simplification** down to the budget. Silhouette and large volumes survive; small detail is dropped.
3. **New UV atlas** (xatlas) for the light mesh, so the master's UVs need not survive the simplification.
4. **Bake**: each texel of the new atlas takes the colour and the normal of the nearest master surface (facing the same way, so
   thin walls do not leak). Output: a base-colour texture and a tangent-space (OpenGL, green up) normal map that re-creates the small detail.
5. **Check**: the triangle count must not exceed the budget (otherwise the job fails) and the surface deviation (mean / 95th percentile / max,
   as a percentage of the bounding-box diagonal) is recorded.

| Parameter | Default | Meaning |
|---|---|---|
| `polygon_budget` | `10000` | Triangles of `model.glb`. `0` = skip the stage and deliver the engine mesh. Minimum otherwise: 200. |
| `lowpoly_texture_size` | `2048` | Base-colour and normal texture of the light model (512–4096). |
| `bake_normals` | `true` | Bake the master's detail into a normal map. |
| `keep_master` | `false` | Also store the dense mesh as `master.glb` (large). |

Presets in the dashboard: **Low poly** 3,000 · **Mid poly** 10,000 (default) · **Detailed** 30,000 · **High quality** 100,000 / 500,000 · **No reduction** (the engine's own dense mesh). Choose **Custom value…** to type any budget from 200 to 2,000,000 triangles. With a budget set you can also pick the final texture (512–8192 px), turn the baked normal map off and keep the dense mesh as `master.glb`. A budget above the engine mesh just remaps and retextures it.
Measured on a synthetic 287 k-triangle textured model: 10,000 triangles, 1 MB GLB, mean deviation 0.04 % of the diagonal, 10 s on a laptop CPU.
The stage needs `fast-simplification`, `xatlas` and `scipy` (`requirements-lowpoly.txt`, installed in the engine worker image). A worker advertises
the feature `engine.polygon-budget` only when they are importable, and the scheduler only gives it jobs from this version on — so an
older worker never receives a job it cannot understand (it simply stays idle until it is updated).

**Limits (honest):** quadric simplification does not understand semantics — very thin parts (antennas, wires, cloth edges) can thin out or
vanish at small budgets, and the budget is a ceiling, not a target: the model keeps as many triangles as it needs up to it. If a subject is
unrecognisable at 3,000 triangles, use 10,000 or more.

### Known behaviour
* trellis-cli crashes with a segmentation fault on very large meshes when the process has the default 8 MB stack; the worker
  container therefore runs with an **unlimited stack** (`ulimits: stack: -1` in `docker-compose.engines.yml`).
* A 1536 resolution can abort for lack of GPU memory on smaller cards.
* Light, textured meshes are previewed by surface sampling; very dense ones by vertex splatting.

## Text → reference image
`reference.generate` uses **Z-Image-Turbo** to create a 1024 px reference from a prompt (up to 1600 characters, deterministic by
seed). That image is then fed to an engine. Only machines with the Z-Image weights run this step.

## Vision (reading images)
Image reading goes through the HTS AI Gateway (below) with the `assetforge-vision` alias. It answers two tasks: the older structured
*describe* task and the open-vocabulary **identify** task (subject, description, tier). The local Qwen2.5-VL service in `generators/vision`
(`Dockerfile.vlm`, `Dockerfile.vlm-gpu`) is kept only for offline benchmarks (`scripts/vlm`); the API no longer calls it. To use a local model,
put it behind the gateway (for example Ollama on the GPU box) and map `assetforge-vision` to it there.

## HTS AI Gateway (the only AI path)
`ASSETFORGE_LLM_GATEWAY_URL` and `ASSETFORGE_LLM_GATEWAY_KEY`, set in the server's environment, are the **only** way to the AI: one connection
(OpenAI protocol, `/v1/chat/completions`), like the other HTS AI applications. Without them the AI features are off and the text planner uses its
deterministic rules. AssetForge keeps no AI keys of its own: other keys, limits, budgets and fallbacks belong to the gateway.

* **Image reading** (Hank Assets, `/vision/*`), the **text planner** (`/plan`) and the **AI specification and visual review** all use this
  connection. The same strict schema validation applies to every answer. What the model writes is never executed, with one
  exception: the Blender scripts of the [AI agent](#ai-agent-with-blender-no-gpu), which run in a sandbox.
* **Own aliases**: AssetForge asks for `assetforge-vision` (images) and `assetforge` (text). Whoever runs the gateway swaps the real model without
  touching AssetForge. Every call reserves `ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS` (default 3072) on top of the answer, because reasoning
  models think first.
* **When the gateway says no**, AssetForge waits instead of insisting: the time the gateway asks for (or 60 s) after a rate limit, until the next
  UTC day after a spent budget, 10 minutes after a refused key and 30 seconds after any other failure. Jobs that need the AI are postponed, not
  failed. Correcting the key takes effect at the next restart.
* **A failure never hands out unvalidated data**: image reading reports the error and the planner falls back to the deterministic rules.
* The key is a secret (never in Git, logs or the API). The **HTS AI Gateway** page shows whether the connection answers, the models it offers and
  AssetForge's own requests and tokens; its address is shown to administrators only.
* **Outside the gateway** (for now): text-to-image generation (`reference.generate`, Z-Image) and 3D reconstruction run on the GPU workers.

## AI agent with Blender (no GPU)
`agent.object` builds the thing in a picture without a reconstruction engine: the gateway's vision model **writes a Blender script**, the worker runs
it, renders the model and sends the renders back, and the model scores the likeness and corrects its script. The round with the best score becomes
the asset. Choose **AI agent (Blender)** as the 3D AI in Hank Assets, or send `job_type: "agent.object"` with `reference_ids`, `polygon_budget`,
`max_iterations` and `target_score`.

* **Worker:** any CPU worker with Blender on Linux with Landlock (kernel 6.12 or newer). At its start the worker builds a small model in the
  sandbox; when that fails it does not offer `agent.object`, and its log says why.
* **Sandbox** (`pipeline/export/assetforge_export/sandbox.py`): the script has no network, no secrets, no other processes or programs, and can write only
  in its own folder. Memory (4 GB), disk (512 MB) and time (5 minutes) are limited. What it made is also measured and rendered in the sandbox, and a GLB
  that points to other files is refused.
* **Pictures:** cut-outs (transparent background) work best. Their outline and colours are measured, and every render is compared with the real outline
  from the camera angle that the model estimated. In the end the picture itself is projected onto the model, so labels, rust and grain are real. With a
  background nothing can be measured or projected: the model judges by eye and the result has plain colours.
* **Parts from the real outline:** for everything seen from its broad side the script calls `cut()`, which takes a part straight out of the outline of the
  cut-out and gives it depth and a rounded rim. The AI only decides the parts, their depth and their materials. When the outline overlap is 92% and the
  score 6 or better, no more rounds are asked for.
* **Result:** light models, very close to the picture from the front: tools, clothes, animals, food. Seen from the side they are a rounded relief of the
  picture, and the back repeats the front. Things photographed from above at an angle (cans, pans, devices) are built freely and are less exact; what the
  picture does not show has plain colours.
* **Time:** nearly all of it is the model writing, about two minutes for a model with `cut()` on a local one, and up to a quarter of an hour for a free build. The asset keeps `agent/script.json` (the script) and every round
  in `agent/history.json`; the Library shows them under the 3D preview.

## Adaptive GPU parallelism
An NVIDIA worker can run **several jobs at once**; how many is decided by the server, with no fixed number per machine:
* **Memory admission:** a job starts only if the free VRAM/RAM (telemetry) minus what the running jobs reserved, minus a margin, fits it. The reservation comes from the history of **solo** runs (80th percentile, not the worst case). Recent failures raise the reservation and pause the engine for a while.
* **Throughput governor:** per GPU the server measures real jobs/hour at each level of parallelism (last 24 h). It tries the next level; if more jobs together did not raise throughput by at least 5%, it keeps the lower level (a saturated GPU gains nothing from more jobs). With fresh data it explores again.
* **Cap:** `ASSETFORGE_GPU_MAX_PARALLEL` (default 4). `GET /queue/state` shows, per GPU, how many jobs run and the measured throughput per level (`gpus[].by_parallelism`), and the queue explains when a job waits for this.
* In practice: the Spark (128 GB unified memory) tends to run several; the 4090 (24 GB) runs more than one only when the jobs are small.

## Other providers
* **Procedural** generators need no AI.
* **Intel AI (ComfyUI)** — text/image to 3D through Intel Arc workflows. **Disabled by default** and never validated on real hardware.
* **TripoSR / Stable Fast 3D** — CPU/GPU image-to-3D from earlier phases; kept in the repository, not part of the current NVIDIA setup.

## Licences
Models are third-party: TRELLIS.2 (MIT), Pixal3D, Z-Image-Turbo, Qwen2.5-VL and others each carry their own licence. Read
`docs/MODEL_LICENSES.md` and `docs/INTEL_AI.md` §4 and re-check the current text before commercial use. This is not legal advice.
Weights are downloaded only by explicit operator action, with SHA-256 verification, and the system runs offline afterwards.
