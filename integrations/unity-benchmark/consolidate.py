"""Consolidates COMPLETE benchmark runs (any number of run folders, one or more scenes each) into CSV, JSON, Markdown and charts.

    python consolidate.py --out results/current --run probe-umbra=<runs>/probe-umbra --run full-city-0500=<runs>/full-city-0500 [--scene-filter city-0100,city-0500]

Only runs that have complete.txt are read. Everything is computed from the player's own frames.csv / scenes.csv and the Windows counters; a counter that was not
collected is written as "unavailable" (never estimated). 1% low = 1000 / mean frame time of the slowest 1 % of frames (README definition).
"""

import argparse
import csv
import json
import statistics
from datetime import datetime
from pathlib import Path

N_A = "unavailable"


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, skipinitialspace=True))


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def pct(sorted_values, q):
    return sorted_values[min(len(sorted_values) - 1, int(len(sorted_values) * q))]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_run(label, path):
    if not (path / "complete.txt").is_file():
        raise SystemExit(f"{path} is not a complete run (no complete.txt)")
    env = (path / "environment.txt").read_text(encoding="utf-8").splitlines()
    scenes = {(r["scenario"], r["mode"]): r for r in rows(path / "scenes.csv")}
    frames = {}
    for r in rows(path / "frames.csv"):
        frames.setdefault((r["scenario"], r["mode"]), []).append(r)
    proc = [(ts(r["timestamp_utc"]), float(r["rss_bytes"])) for r in rows(path / "windows-process-memory.csv")] if (path / "windows-process-memory.csv").is_file() else []
    gpu = [(ts(r["timestamp_utc"]), float(r["dedicated_bytes"]), float(r["shared_bytes"])) for r in rows(path / "windows-gpu-memory.csv")] if (path / "windows-gpu-memory.csv").is_file() else []
    out = []
    for key, fr in frames.items():
        sc = scenes[key]
        ms = [float(r["frame_ms"]) for r in fr]
        s = sorted(ms)
        worst = s[-max(1, len(s) // 100):]
        t0, t1 = ts(sc["start_utc"]), ts(sc["end_utc"])
        rss_win = [v for t, v in proc if t0 <= t <= t1]
        gpu_win = [(d, sh) for t, d, sh in gpu if t0 <= t <= t1]
        sparse = lambda col: [num(r[col]) for r in fr if num(r[col]) is not None]
        used, drv, tex, rss_player = sparse("unity_used_bytes"), sparse("gfx_driver_bytes"), sparse("texture_bytes"), sparse("process_rss_bytes")
        mean = statistics.fmean(ms)
        out.append({
            "run": label, "profile": sc["profile"], "scene": key[0], "mode": key[1], "instances": int(sc["instances"]), "frames": len(ms),
            "fps_mean": round(1000 / mean, 2), "fps_1pct_low": round(1000 / statistics.fmean(worst), 2),
            "frame_ms_mean": round(mean, 2), "frame_ms_p95": round(pct(s, .95), 2), "frame_ms_p99": round(pct(s, .99), 2), "frame_ms_max": round(s[-1], 2),
            "draw_calls_mean": round(statistics.fmean(float(r["draw_calls"]) for r in fr), 1),
            "instanced_draw_calls_mean": round(statistics.fmean(float(r["instanced_draw_calls"]) for r in fr), 1),
            "rendered_triangles_mean": round(statistics.fmean(float(r["rendered_triangles"]) for r in fr)),
            "unity_used_mb_max": round(max(used) / 1048576) if used else N_A,
            "process_rss_mb_peak": round(max(rss_win or rss_player) / 1048576) if (rss_win or rss_player) else N_A,
            "gfx_driver_mb_max": round(max(drv) / 1048576) if drv else N_A, "texture_mb": round(max(tex) / 1048576) if tex else N_A,
            "gpu_dedicated_mb_peak": round(max(d for d, _ in gpu_win) / 1048576) if gpu_win else N_A,
            "gpu_shared_mb_peak": round(max(sh for _, sh in gpu_win) / 1048576) if gpu_win else N_A,
            "frustum_inside": int(sc["frustum_inside"]), "frustum_outside": int(sc["frustum_outside"]), "animated_npcs": int(sc["animated_npcs"]),
            "moving_vehicles": int(sc["moving_vehicles"]), "occlusion_data_bytes": int(sc["occlusion_data_bytes"]),
            "lod_transitions": N_A, "cpu_utilization": N_A, "gpu_utilization": N_A, "load_time_s": N_A,
        })
    return out, env


def charts(data, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    scenes = sorted({d["scene"] for d in data}, key=lambda s: next(x["instances"] for x in data if x["scene"] == s))
    modes = ["native", "no-lods", "instancing", "occlusion", "narrow-frustum"]
    colors = {"native": "#4c78a8", "no-lods": "#e45756", "instancing": "#54a24b", "occlusion": "#b279a2", "narrow-frustum": "#f58518"}
    for metric, title, fname, unit in (("fps_mean", "FPS medio", "fps.png", "FPS"), ("fps_1pct_low", "1% low", "fps_1pct_low.png", "FPS"),
                                       ("frame_ms_p99", "Frame time p99", "frame_ms_p99.png", "ms"), ("draw_calls_mean", "Draw calls (media)", "draw_calls.png", "draw calls"),
                                       ("rendered_triangles_mean", "Triangulos renderizados (media)", "triangles.png", "triangulos")):
        fig, ax = plt.subplots(figsize=(8, 4.2))
        w = 0.16
        for i, m in enumerate(modes):
            vals = [next((d[metric] for d in data if d["scene"] == s and d["mode"] == m), 0) for s in scenes]
            ax.bar([x + (i - 2) * w for x in range(len(scenes))], vals, w, label=m, color=colors[m])
        ax.set_xticks(range(len(scenes)))
        ax.set_xticklabels([f'{s}\n({next(x["instances"] for x in data if x["scene"] == s)} inst.)' for s in scenes])
        ax.set_ylabel(unit)
        ax.set_title(f"{title} - Intel UHD (iGPU), Direct3D 11, 1920x1080")
        ax.legend(fontsize=8)
        ax.grid(axis="y", alpha=.3)
        fig.tight_layout()
        fig.savefig(out / fname, dpi=130)
        plt.close(fig)
    # frame time vs triangles (native): the empirical cost of triangles on this iGPU
    pts = [(d["rendered_triangles_mean"] / 1e6, d["frame_ms_mean"], d["scene"], d["mode"]) for d in data]
    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    for m in modes:
        xs = [p[0] for p in pts if p[3] == m]
        ys = [p[1] for p in pts if p[3] == m]
        ax.scatter(xs, ys, label=m, color=colors[m])
    ax.set_xlabel("milhoes de triangulos por frame")
    ax.set_ylabel("frame time medio (ms)")
    ax.set_title("Custo por triangulo nesta iGPU")
    ax.legend(fontsize=8)
    ax.grid(alpha=.3)
    fig.tight_layout()
    fig.savefig(out / "frame_time_vs_triangles.png", dpi=130)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--run", action="append", required=True, help="label=path")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    data, env = [], None
    for spec in a.run:
        label, p = spec.split("=", 1)
        d, e = load_run(label, Path(p))
        data += d
        env = env or e
    data.sort(key=lambda d: (d["instances"], ["native", "no-lods", "instancing", "occlusion", "narrow-frustum"].index(d["mode"])))
    keys = list(data[0])
    with (a.out / "results.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(data)
    (a.out / "results.json").write_text(json.dumps({"environment": env, "rows": data}, indent=1), encoding="utf-8")
    charts(data, a.out)
    print(f"{len(data)} rows -> {a.out}")


if __name__ == "__main__":
    main()
