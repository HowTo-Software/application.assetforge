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
A job produces `model.glb`, `thumbnail.png`, `manifest.json` and `validation.json`, plus optional LODs and BLEND/FBX when Blender
is present. Options include resolution, seed, texture size and `skip_decimation` (default `true`: keep the raw mesh, which can have
8 M+ faces; turn it off to reduce to a game-ready count). The manifest records engine, weights version, parameters and licence.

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
