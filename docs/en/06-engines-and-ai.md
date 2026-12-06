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

Presets in the dashboard: **Low poly** 3,000 · **Mid poly** 10,000 (default) · **Detailed** 30,000 · **No reduction**. Choose **Custom value…** to type any budget from 200 to 500,000 triangles.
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
A local vision-language model (**Qwen2.5-VL**) runs as a small HTTP service (`generators/vision`, Dockerfiles `Dockerfile.vlm` for CPU and
`Dockerfile.vlm-gpu` for GPU). It answers two tasks: the older structured *describe* task and the open-vocabulary **identify** task
(subject, description, tier). The API tries the URLs in `ASSETFORGE_VLM_URL` in order (GPU first, CPU as fallback), authenticated by
`ASSETFORGE_VLM_TOKEN`. The CPU service is slow; use it only as a safety net.

## Other providers
* **Procedural** generators need no AI.
* **Intel AI (ComfyUI)** — text/image to 3D through Intel Arc workflows. **Disabled by default** and never validated on real hardware.
* **TripoSR / Stable Fast 3D** — CPU/GPU image-to-3D from earlier phases; kept in the repository, not part of the current NVIDIA setup.

## Licences
Models are third-party: TRELLIS.2 (MIT), Pixal3D, Z-Image-Turbo, Qwen2.5-VL and others each carry their own licence. Read
`docs/MODEL_LICENSES.md` and `docs/INTEL_AI.md` §4 and re-check the current text before commercial use. This is not legal advice.
Weights are downloaded only by explicit operator action, with SHA-256 verification, and the system runs offline afterwards.
