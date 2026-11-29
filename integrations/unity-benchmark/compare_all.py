"""Cross-profile comparison (current, light, p5k, p10k, p20k) from the already consolidated results.csv files.

    python compare_all.py --out results/intermediate

Only measured values; a (profile, scene, mode) with no complete run is simply absent (never estimated). For repeated runs the PRIMARY measurement is kept
(runs whose name starts with `util` are repetitions with CPU/GPU sampling and are excluded; `p5-` runs are preferred over earlier partial ones).
Triangles per instance = rendered_triangles_mean / instances (rendered, after LOD and culling: it is not the asset budget).
"""
import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).parent
PROFILES = [("current", HERE / "results/current"), ("light", HERE / "results/intermediate/light"), ("p5k", HERE / "results/intermediate/p5k"),
            ("p10k", HERE / "results/intermediate/p10k"), ("p20k", HERE / "results/intermediate/p20k")]
MODES = ["native", "no-lods", "instancing", "occlusion", "narrow-frustum"]


def load(folder):
    rows = {}
    with (folder / "results.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["run"].startswith("util"):
                continue
            key = (r["scene"], r["mode"])
            if key not in rows or r["run"].startswith("p5-"):
                rows[key] = r
    return rows


def num(r, k):
    try:
        return float(r[k])
    except (KeyError, ValueError, TypeError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    data = {name: load(folder) for name, folder in PROFILES if (folder / "results.csv").is_file()}
    scenes = sorted({k[0] for d in data.values() for k in d}, key=lambda s: int(s.split("-")[1]))
    out = []
    for scene in scenes:
        for mode in MODES:
            for name, d in data.items():
                r = d.get((scene, mode))
                if not r:
                    continue
                inst = num(r, "instances")
                out.append({"scene": scene, "mode": mode, "profile": name, "instances": int(inst), "fps_mean": num(r, "fps_mean"), "fps_1pct_low": num(r, "fps_1pct_low"),
                            "frame_ms_mean": num(r, "frame_ms_mean"), "frame_ms_p99": num(r, "frame_ms_p99"), "draw_calls_mean": num(r, "draw_calls_mean"),
                            "rendered_triangles_mean": num(r, "rendered_triangles_mean"),
                            "rendered_triangles_per_instance": round(num(r, "rendered_triangles_mean") / inst, 1), "process_rss_mb_peak": num(r, "process_rss_mb_peak")})
    with (a.out / "compare_all.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(out[0]))
        w.writeheader()
        w.writerows(out)
    # Markdown: native mode, one table
    lines = ["# Comparação entre perfis (modo native, medições reais)", "",
             "| Cena | Perfil | FPS | 1% low | frame ms | tri renderizados | tri/instância | draw calls | RSS pico (MB) |", "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in out:
        if r["mode"] == "native":
            lines.append(f"| {r['scene']} | {r['profile']} | {r['fps_mean']:.1f} | {r['fps_1pct_low']:.1f} | {r['frame_ms_mean']:.2f} | {r['rendered_triangles_mean']:,.0f} | "
                         f"{r['rendered_triangles_per_instance']:,.0f} | {r['draw_calls_mean']:.0f} | {r['process_rss_mb_peak']:.0f} |")
    (a.out / "compare_all.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Charts (native)
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.6))
    for name in data:
        pts = sorted((r["instances"], r["fps_mean"], r["frame_ms_mean"], r["rendered_triangles_mean"]) for r in out if r["profile"] == name and r["mode"] == "native")
        ax[0].plot([p[0] for p in pts], [p[1] for p in pts], marker="o", label=name)
        ax[1].plot([p[3] / 1e6 for p in pts], [p[2] for p in pts], marker="o", label=name)
    ax[0].set(xscale="log", yscale="log", xlabel="instâncias", ylabel="FPS", title="FPS × instâncias (native)")
    ax[1].set(xlabel="triângulos renderizados (milhões)", ylabel="frame ms", title="Tempo de quadro × triângulos (native)")
    for x in ax:
        x.grid(alpha=.3)
        x.legend()
    fig.tight_layout()
    fig.savefig(a.out / "compare_all.png", dpi=130)
    print(len(out), "linhas ->", a.out)


if __name__ == "__main__":
    main()
