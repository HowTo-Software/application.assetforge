# 1. Overview

AssetForge is a **self-hosted, distributed 3D asset factory** for games. You give it reference images (or a text prompt) and it
produces game-ready 3D models (GLB, optionally BLEND/FBX, LODs, thumbnails, a manifest and a validation report), catalogues them
in a library and spreads the work across the machines you own. No paid cloud service is required.

## What it does

| Capability | Summary |
|---|---|
| **Hank Assets** | Bulk upload of images or archives (zip/tar, up to 5 GB each), automatic reading by a local vision AI, one 3D model per asset in a queue. See [Hank Assets](05-hank-assets.md). |
| **3D Reconstruction (Engine Lab)** | Image-to-3D with TRELLIS.2 and Pixal3D on NVIDIA GPUs; text-to-reference-image with Z-Image-Turbo. See [Engines and AI](06-engines-and-ai.md). |
| **Procedural generators** | Deterministic building generators (13 categories, 5 styles, 15 palettes) exported through Blender headless or a built-in engine. |
| **Asset preparation** | Cleanup, LODs sized by on-screen size, collisions, texture bake, FBX/GLB/BLEND export, Unity-ready packages. |
| **Library** | Versioned catalogue with 3D viewer, colour thumbnails, search and download. |
| **Distributed queue** | Pull-based workers with leases, heartbeats, retries, cancellation and admission control by hardware telemetry. |

## Principles

1. **Nothing is simulated.** A feature is marked done only after a real run; limits are documented as limits.
2. **Open vocabulary.** There are no fixed asset categories. The vision AI names what it sees ("dog", "revolver", "motorbike");
   an internal coarse *tier* (`building`, `vehicle`, `npc`, `prop`) is derived only to estimate time and memory.
3. **Done means files.** A job completes only when the server has re-hashed and re-parsed the uploaded files.
4. **Be a good neighbour.** Workers respect CPU/RAM/VRAM limits and never kill other services' work.
5. **Self-hosted.** Your images, models and weights stay on your machines.

## Documentation map

| Document | Audience |
|---|---|
| [2. Architecture](02-architecture.md) | Everyone who needs the big picture |
| [3. Getting started](03-getting-started.md) | First-time users and developers |
| [4. User guide](04-user-guide.md) | People using the dashboard |
| [5. Hank Assets](05-hank-assets.md) | Bulk image-to-3D workflow |
| [6. Engines and AI](06-engines-and-ai.md) | AI models and their limits |
| [7. Machines and deployment](07-machines-and-deployment.md) | Operators |
| [8. Operations](08-operations.md) | Operators |
| [9. Security](09-security.md) | Operators and reviewers |
| [10. Development](10-development.md) | Contributors |
| [11. Troubleshooting](11-troubleshooting.md) | Everyone |
| [12. API reference](12-api-reference.md) | Integrators (generated) |
| [13. Configuration reference](13-configuration.md) | Operators (generated) |

> The older files directly under `docs/` (for example `HANDOFF.md`, `DEPLOYMENT.md`) are a **historical engineering log**. They keep
> measurements and decisions but some statements are outdated. When they disagree with this documentation, this documentation wins.
