"""Charts for the current-vs-light comparison (reads compare.json written by compare_profiles.py)."""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

out = Path(sys.argv[1])
d = [r for r in json.load(open(out / "compare.json")) if r["mode"] == "native"]
N = {"city-0100": 100, "city-0500": 500, "city-1000": 1000, "city-2000": 2000, "city-4096": 4096}
num = lambda v: isinstance(v, (int, float))


def series(prof, key):
    pts = [(N[r["scene"]], r[f"{prof}_{key}"]) for r in d if num(r.get(f"{prof}_{key}"))]
    return [p[0] for p in pts], [p[1] for p in pts]


for key, title, fname, log in (("fps_mean", "FPS medio (modo native)", "cmp_fps.png", True), ("frame_ms_p99", "Frame time p99 (ms)", "cmp_p99.png", True),
                               ("process_rss_mb_peak", "RSS pico do processo (MB)", "cmp_rss.png", False), ("rendered_triangles_mean", "Triangulos renderizados", "cmp_triangles.png", True),
                               ("draw_calls_mean", "Draw calls", "cmp_draws.png", False), ("gpu_shared_mb_peak", "Memoria grafica compartilhada pico (MB; dedicada = 0)", "cmp_gpu_shared.png", False)):
    fig, ax = plt.subplots(figsize=(7, 4))
    for prof, color in (("current", "#e45756"), ("light", "#54a24b")):
        x, y = series(prof, key)
        ax.plot(x, y, "o-", label=prof, color=color)
    ax.set_xscale("log")
    if log:
        ax.set_yscale("log")
    ax.set_xlabel("instancias")
    ax.set_title(f"{title} - Intel UHD, D3D11, 1920x1080")
    ax.legend()
    ax.grid(alpha=.3, which="both")
    ax.set_xticks(list(N.values()))
    ax.set_xticklabels([str(v) for v in N.values()])
    fig.tight_layout()
    fig.savefig(out / fname, dpi=130)
    plt.close(fig)

# decomposition of the frame time with the 7-point fit
pts = [(prof, N[r["scene"]], r[f"{prof}_rendered_triangles_mean"] / 1e6, r[f"{prof}_frame_ms_mean"]) for r in d for prof in ("current", "light") if num(r.get(f"{prof}_fps_mean"))]
X = np.array([[1, p[1], p[2]] for p in pts])
y = np.array([p[3] for p in pts])
a, b, c = np.linalg.lstsq(X, y, rcond=None)[0]
fig, ax = plt.subplots(figsize=(9, 4.2))
labels = [f"{p[0]}\n{p[1]}" for p in pts]
fixed, inst, geo = np.full(len(pts), a), np.array([b * p[1] for p in pts]), np.array([c * p[2] for p in pts])
ax.bar(labels, fixed, label=f"fixo ({a:.1f} ms)", color="#bab0ac")
ax.bar(labels, inst, bottom=fixed, label=f"por instancia ({b * 1000:.2f} us/inst.)", color="#4c78a8")
ax.bar(labels, geo, bottom=fixed + inst, label=f"geometria ({c:.2f} ms/M tri)", color="#e45756")
ax.set_yscale("log")
ax.set_ylabel("frame time modelado (ms, escala log)")
ax.set_title("Decomposicao do frame time (ajuste com 7 pontos; ver RESULTS.md)")
ax.legend(fontsize=8)
fig.tight_layout()
fig.savefig(out / "cmp_frame_decomposition.png", dpi=130)
print("charts ok")
