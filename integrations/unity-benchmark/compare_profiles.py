"""Direct comparison of the `current` and `light` profiles, from COMPLETE runs only.

    python compare_profiles.py --out results/compare \
        --current current=<runs>/probe-umbra --current current=<runs>/full-city-0500 \
        --light   light=<runs>/p5-city-0100 ...  [--rep current=<runs>/util-city-0100 ...] [--rep-light light=<runs>/util-city-0500 ...]

Every number comes from the player's frames.csv / scenes.csv and the Windows counters (reuses consolidate.load_run). `--rep*` runs are REPETITIONS (same scene, same
mode, run again, optionally with CPU/GPU sampling): they give the run-to-run spread and the utilisation columns, never replace the first measurement.
Utilisation: windows-utilization.csv (process CPU % of one core, GPU 3D-engine %); absent = "unavailable".
"""

import argparse
import csv
import json
import statistics
from datetime import datetime
from pathlib import Path

from consolidate import N_A, load_run, rows, ts

MODES = ["native", "no-lods", "instancing", "occlusion", "narrow-frustum"]


def utilisation(run_dir, scene_rows):
    f = run_dir / "windows-utilization.csv"
    if not f.is_file():
        return {}
    samples = [(ts(r["timestamp_utc"]), float(r["process_cpu_percent_of_one_core"] or 0), float(r["logical_cores"]), float(r["gpu_3d_engine_percent"] or 0),
                float(r["gpu_all_engines_percent"] or 0)) for r in rows(f)]
    out = {}
    for r in scene_rows:
        win = [s for s in samples if ts(r["start_utc"]) <= s[0] <= ts(r["end_utc"])]
        if win:
            out[(r["scenario"], r["mode"])] = {
                "cpu_percent_of_one_core_mean": round(statistics.fmean(s[1] for s in win), 1),
                "cpu_percent_of_machine_mean": round(statistics.fmean(s[1] / s[2] for s in win), 1),
                "gpu_3d_percent_mean": round(statistics.fmean(s[3] for s in win), 1), "gpu_all_engines_percent_mean": round(statistics.fmean(s[4] for s in win), 1),
                "utilization_samples": len(win)}
    return out


def collect(specs, tag):
    data = {}
    for spec in specs:
        label, p = spec.split("=", 1)
        path = Path(p)
        d, _ = load_run(label, path)
        util = utilisation(path, rows(path / "scenes.csv"))
        for row in d:
            row = dict(row, **util.get((row["scene"], row["mode"]), {}))
            data[(tag, row["scene"], row["mode"])] = row
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--current", action="append", required=True)
    ap.add_argument("--light", action="append", required=True)
    ap.add_argument("--rep-current", action="append", default=[])
    ap.add_argument("--rep-light", action="append", default=[])
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    cur, lig = collect(a.current, "current"), collect(a.light, "light")
    rc, rl = collect(a.rep_current, "current"), collect(a.rep_light, "light")
    scenes = sorted({k[1] for k in list(cur) + list(lig)}, key=lambda s: int(s.split("-")[1]))
    out = []
    for scene in scenes:
        for mode in MODES:
            c, l = cur.get(("current", scene, mode)), lig.get(("light", scene, mode))
            if not c and not l:
                continue
            row = {"scene": scene, "mode": mode}
            for name, r, rep in (("current", c, rc.get(("current", scene, mode))), ("light", l, rl.get(("light", scene, mode)))):
                keys = ["fps_mean", "fps_1pct_low", "frame_ms_mean", "frame_ms_p95", "frame_ms_p99", "draw_calls_mean", "rendered_triangles_mean", "process_rss_mb_peak",
                        "unity_used_mb_max", "gfx_driver_mb_max", "gpu_shared_mb_peak", "gpu_dedicated_mb_peak"]
                for k in keys:
                    row[f"{name}_{k}"] = r[k] if r else N_A
                if rep and r:
                    row[f"{name}_repeat_fps_mean"] = rep["fps_mean"]
                    row[f"{name}_repeat_spread_pct"] = round(abs(rep["fps_mean"] - r["fps_mean"]) / r["fps_mean"] * 100, 1)
                    for k in ("cpu_percent_of_one_core_mean", "cpu_percent_of_machine_mean", "gpu_3d_percent_mean", "gpu_all_engines_percent_mean"):
                        row[f"{name}_{k}"] = rep.get(k, N_A)
                else:
                    row[f"{name}_repeat_fps_mean"] = N_A
            if c and l:
                row["fps_ratio_light_over_current"] = round(l["fps_mean"] / c["fps_mean"], 2)
                row["triangles_ratio_light_over_current"] = round(l["rendered_triangles_mean"] / c["rendered_triangles_mean"], 4)
                row["rss_ratio_light_over_current"] = round(l["process_rss_mb_peak"] / c["process_rss_mb_peak"], 3) if isinstance(c["process_rss_mb_peak"], (int, float)) and isinstance(l["process_rss_mb_peak"], (int, float)) else N_A
            out.append(row)
    keys = list(dict.fromkeys(k for r in out for k in r))
    with (a.out / "compare.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(out)
    (a.out / "compare.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(len(out), "rows ->", a.out)


if __name__ == "__main__":
    main()
