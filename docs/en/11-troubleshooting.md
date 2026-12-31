# 11. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Worker shows **offline** / "Maintenance" | The container is stopped or the machine was reinstalled; token or API URL wrong | Check `docker ps` on the worker machine and `docker logs`; redeploy the worker; re-register and update its env file ([Machines](07-machines-and-deployment.md)). |
| Job **failed** with HTTP **413** at upload | Only when an operator set `ASSETFORGE_MAX_UPLOAD_MB` to a number (the default `0` = no cap) and the GLB is larger | Raise or unset the cap. Models are light by default now (10,000 triangles), so this should not happen. |
| Job stays queued and only an **older worker** is online | Jobs now require the `engine.polygon-budget` capability | Update the worker image (it must contain `fast-simplification`, `xatlas`, `scipy`) — see [Machines](07-machines-and-deployment.md). |
| Engine crashes with **exit -11** (segfault) in the UV step | Default 8 MB stack on a huge mesh | Run the worker with `--ulimit stack=-1` (already in `docker-compose.engines.yml`). |
| Engine aborts at resolution 1536 | Not enough GPU memory | Use 1024, free VRAM (stop other GPU services), or another machine. |
| Job stays **queued** | No worker with that engine on the chosen machine, or the worker is paused/out of its time window/over its CPU limit | Look at **Workers**, or at *jobs with a compatible worker* in **Diagnostics**; clear the machine restriction; check reservations. |
| Thumbnail looks **grey dots** | Old worker without the colour preview | Update the worker image (preview code in `engine_job.py`). |
| Sign-in returns **429** | Too many wrong passwords for that user and address | Wait five minutes. |
| API will not start in production | Missing `SECRET_KEY`, or `ADMIN_PASSWORD` on first start | Set them in the environment ([Configuration](13-configuration.md)). |
| Upload fails or stalls | Proxy body limit, no disk space, hash mismatch | Parts are 8 MiB (below common limits); free disk (`ASSETFORGE_IMPORT_MIN_FREE_GB`); resume with `--resume`. |
| Hank Assets shows no reading / "subject" empty | HTS AI Gateway unreachable, wrong key, or no `assetforge-vision` alias | Open **HTS AI Gateway**, or run the function check with AI in **Diagnostics**: it names the reason. Then check `ASSETFORGE_LLM_GATEWAY_URL` / `ASSETFORGE_LLM_GATEWAY_KEY` and the alias on the gateway. |
| `.blend` / `.fbx` refused | Blender not available on that worker | Install Blender or use a worker that has it; GLB still works. |
| Image refused at import | Not PNG/JPEG/WEBP, outside 64–4096 px, over 10 MB, or from a refused archive member | Read the shipment warnings; fix and re-send. |
| Deploy on a CPU-limited central node is slow or risky | Rebuilding large images there | Use the thin-overlay method ([Machines](07-machines-and-deployment.md)). |

## Getting help
Collect: the **request ID** shown with the error, the result of the function check (Diagnostics), the job id and its error/log, the worker's telemetry, `docker logs` of the affected container, the version shown at the
bottom of the sidebar, and what changed recently. Then open an issue (never paste tokens, passwords or private addresses).
The historical `docs/HANDOFF.md` lists many pitfalls with measured causes.
