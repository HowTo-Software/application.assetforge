"""Game-ready low-poly version of a dense reconstruction (the "polygon budget" stage).

The AI engines return a very dense, textured master (hundreds of thousands to millions of triangles). A game needs something
a hundred times lighter that is still recognisable, so this module builds it in four measured steps:

1. **Surface samples of the master** (position, smooth normal, colour from its texture): the reference the bake reads from.
2. **Quadric edge-collapse simplification** down to the triangle budget. The silhouette and the big volumes survive; the small
   detail is what gets thrown away.
3. **A new UV atlas** (xatlas) for the light mesh, so the master's own UVs do not have to survive the simplification.
4. **A bake**: every texel of the new atlas is moved onto the light surface and takes the colour and the normal of the nearest
   master surface, so detail the triangles cannot hold is repainted into a base-colour texture and a tangent-space normal map.

Nothing here needs Blender or a GPU. ``fast-simplification``, ``xatlas`` and ``scipy`` are only required when this stage runs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import trimesh
from PIL import Image


class LowPolyError(RuntimeError):
    """The light version could not be produced (missing library, degenerate input, impossible budget)."""


@dataclass
class LowPolyResult:
    mesh: trimesh.Trimesh
    report: dict


MIN_BUDGET = 200
SAMPLE_FLOOR, SAMPLE_CAP = 2_000_000, 6_000_000
GREY = np.array([170, 170, 170], dtype=np.float32)


def _libraries():
    try:
        import fast_simplification
        import scipy.ndimage
        import scipy.spatial
        import xatlas
    except ImportError as exc:  # pragma: no cover - depends on the image
        raise LowPolyError(f"o estágio low-poly precisa de fast-simplification, xatlas e scipy ({exc})") from exc
    return fast_simplification, xatlas, scipy.spatial, scipy.ndimage


def vertex_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Area-weighted, unit-length smooth normals (plain numpy)."""
    tri = vertices[faces]
    face_normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])  # length = 2 * area, so the weighting is built in
    out = np.zeros_like(vertices, dtype=np.float64)
    for axis in range(3):
        for corner in range(3):
            out[:, axis] += np.bincount(faces[:, corner], weights=face_normals[:, axis], minlength=len(vertices))
    length = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.maximum(length, 1e-12)


def _bilinear(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """Colour at glTF/trimesh UVs (v up) with wrap-around and bilinear filtering."""
    h, w = image.shape[:2]
    x = (uv[:, 0] % 1.0) * w - 0.5
    y = ((1.0 - (uv[:, 1] % 1.0)) * h) - 0.5
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - x0)[:, None].astype(np.float32), (y - y0)[:, None].astype(np.float32)
    x0, x1 = x0 % w, (x0 + 1) % w
    y0, y1 = y0 % h, (y0 + 1) % h
    top = image[y0, x0] * (1 - fx) + image[y0, x1] * fx
    bottom = image[y1, x0] * (1 - fx) + image[y1, x1] * fx
    return top * (1 - fy) + bottom * fy


def _texture(mesh: trimesh.Trimesh) -> np.ndarray | None:
    material = getattr(mesh.visual, "material", None)
    image = getattr(material, "baseColorTexture", None) or getattr(material, "image", None)
    return None if image is None else np.asarray(image.convert("RGB"), dtype=np.float32)


def sample_master(mesh: trimesh.Trimesh, count: int, seed: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``count`` area-weighted points on the master surface: positions, smooth unit normals and RGB colours (0-255)."""
    rng = np.random.default_rng(seed)
    vertices, faces = np.asarray(mesh.vertices, dtype=np.float64), np.asarray(mesh.faces, dtype=np.int64)
    tri = vertices[faces]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    if not area.sum() > 0:
        raise LowPolyError("o master não tem área de superfície")
    pick = rng.choice(len(faces), size=count, p=area / area.sum())
    r = rng.random((count, 2))
    flip = r.sum(axis=1) > 1
    r[flip] = 1 - r[flip]
    bary = np.stack([1 - r.sum(axis=1), r[:, 0], r[:, 1]], axis=1)
    points = np.einsum("nk,nkd->nd", bary, tri[pick])
    smooth = vertex_normals(vertices, faces)
    normals = np.einsum("nk,nkd->nd", bary, smooth[faces[pick]])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    colors = None
    try:
        image = _texture(mesh)
        uv = getattr(mesh.visual, "uv", None)
        if image is not None and uv is not None and mesh.visual.kind == "texture":
            colors = _bilinear(image, np.einsum("nk,nkd->nd", bary, np.asarray(uv)[faces[pick]]))
        elif mesh.visual.kind == "vertex":
            per_vertex = np.asarray(mesh.visual.vertex_colors)[:, :3].astype(np.float32)
            colors = np.einsum("nk,nkd->nd", bary, per_vertex[faces[pick]]).astype(np.float32)
    except Exception:  # noqa: BLE001 - an unreadable texture must not fail the job: the model is still produced, in grey
        colors = None
    if colors is None:
        colors = np.broadcast_to(GREY, (count, 3)).copy()
    return points, normals, np.asarray(colors, dtype=np.float32)


def weld(vertices: np.ndarray, faces: np.ndarray, tolerance: float = 1e-6) -> tuple[np.ndarray, np.ndarray]:
    """Merge vertices that sit at the same position. The engines duplicate vertices along every UV seam; the simplifier then sees each seam
    as an open border it must keep, and stalls far above the budget (measured: a 1 M triangle master stopped at 41 k). Welded, it reaches it."""
    scale = float(np.ptp(vertices, axis=0).max()) or 1.0
    key = np.round(vertices / (scale * tolerance)).astype(np.int64)
    _, first, inverse = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inverse = inverse.reshape(-1)
    out = inverse[faces]
    keep = (out[:, 0] != out[:, 1]) & (out[:, 1] != out[:, 2]) & (out[:, 0] != out[:, 2])
    return vertices[first], out[keep]


def simplify(vertices: np.ndarray, faces: np.ndarray, budget: int) -> tuple[np.ndarray, np.ndarray]:
    """Quadric edge collapse to at most ``budget`` triangles (a couple of retries when the collapse stops a little above it)."""
    fast_simplification = _libraries()[0]
    vertices, faces = weld(np.asarray(vertices, dtype=np.float64), np.asarray(faces, dtype=np.int64))
    points = np.ascontiguousarray(vertices, dtype=np.float32)
    tris = np.ascontiguousarray(faces, dtype=np.int32)
    target = budget
    for _ in range(6):
        out_v, out_f = fast_simplification.simplify(points, tris, target_count=target, agg=5)
        out_f = np.asarray(out_f, dtype=np.int64)
        out_v = np.asarray(out_v, dtype=np.float64)
        # drop collapsed triangles and the vertices nobody uses any more
        keep = (out_f[:, 0] != out_f[:, 1]) & (out_f[:, 1] != out_f[:, 2]) & (out_f[:, 0] != out_f[:, 2])
        out_f = out_f[keep]
        if len(out_f) <= budget:
            used, inverse = np.unique(out_f, return_inverse=True)
            return out_v[used], inverse.reshape(-1, 3).astype(np.int64)
        target = max(MIN_BUDGET // 2, int(target * budget / len(out_f) * 0.98))
    raise LowPolyError(f"não foi possível reduzir a {budget} triângulos")


def unwrap(vertices: np.ndarray, faces: np.ndarray, normals: np.ndarray, size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """New non-overlapping atlas. Returns (source index of every new vertex, new triangles, UVs in 0..1 with v up)."""
    xatlas = _libraries()[1]
    atlas = xatlas.Atlas()
    atlas.add_mesh(vertices.astype(np.float32), faces.astype(np.uint32), normals.astype(np.float32))
    chart = xatlas.ChartOptions()
    pack = xatlas.PackOptions()
    pack.resolution = size
    pack.padding = 4
    pack.bilinear = True
    pack.create_image = False
    atlas.generate(chart, pack)
    vmapping, indices, uvs = atlas[0]
    uvs = np.asarray(uvs, dtype=np.float64)
    if uvs.max() > 1.5:  # some builds return texel units
        uvs = uvs / np.array([atlas.width, atlas.height], dtype=np.float64)
    return np.asarray(vmapping, dtype=np.int64), np.asarray(indices, dtype=np.int64), np.clip(uvs, 0.0, 1.0)


def tangent_frame(vertices: np.ndarray, faces: np.ndarray, uvs: np.ndarray, normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-vertex tangent (direction of growing u) and bitangent (direction of growing v, v up), orthogonal to the normal."""
    p0, p1, p2 = (vertices[faces[:, i]] for i in range(3))
    t0, t1, t2 = (uvs[faces[:, i]] for i in range(3))
    e1, e2 = p1 - p0, p2 - p0
    d1, d2 = t1 - t0, t2 - t0
    det = d1[:, 0] * d2[:, 1] - d2[:, 0] * d1[:, 1]
    inv = np.where(np.abs(det) > 1e-18, 1.0 / np.where(det == 0, 1, det), 0.0)[:, None]
    tangent = (e1 * d2[:, 1:2] - e2 * d1[:, 1:2]) * inv
    bitangent = (e2 * d1[:, 0:1] - e1 * d2[:, 0:1]) * inv
    acc_t, acc_b = np.zeros_like(vertices), np.zeros_like(vertices)
    for axis in range(3):
        for corner in range(3):
            acc_t[:, axis] += np.bincount(faces[:, corner], weights=tangent[:, axis], minlength=len(vertices))
            acc_b[:, axis] += np.bincount(faces[:, corner], weights=bitangent[:, axis], minlength=len(vertices))
    t = acc_t - normals * np.einsum("ij,ij->i", acc_t, normals)[:, None]
    length = np.linalg.norm(t, axis=1, keepdims=True)
    fallback = np.cross(normals, np.where(np.abs(normals[:, :1]) < 0.9, [[1.0, 0, 0]], [[0, 1.0, 0]]))
    t = np.where(length > 1e-12, t / np.maximum(length, 1e-12), fallback / np.maximum(np.linalg.norm(fallback, axis=1, keepdims=True), 1e-12))
    handed = np.sign(np.einsum("ij,ij->i", np.cross(normals, t), acc_b))
    handed[handed == 0] = 1.0
    return t, np.cross(normals, t) * handed[:, None]


def _rasterize(uvs: np.ndarray, faces: np.ndarray, size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Texel centres covered by each UV triangle: (row, column, triangle, barycentric weights). Rows count from v = 0 (bottom)."""
    rows, cols, tris, weights = [], [], [], []
    pix = uvs[faces] * size  # (T, 3, 2)
    lo = np.clip(np.floor(pix.min(axis=1) - 0.5).astype(np.int64), 0, size - 1)
    hi = np.clip(np.ceil(pix.max(axis=1) - 0.5).astype(np.int64), 0, size - 1)
    a, b, c = pix[:, 0], pix[:, 1], pix[:, 2]
    denom = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
    eps = -1e-4
    for t in range(len(faces)):
        if abs(denom[t]) < 1e-12:
            continue
        xs = np.arange(lo[t, 0], hi[t, 0] + 1) + 0.5
        ys = np.arange(lo[t, 1], hi[t, 1] + 1) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        w0 = ((b[t, 1] - c[t, 1]) * (gx - c[t, 0]) + (c[t, 0] - b[t, 0]) * (gy - c[t, 1])) / denom[t]
        w1 = ((c[t, 1] - a[t, 1]) * (gx - c[t, 0]) + (a[t, 0] - c[t, 0]) * (gy - c[t, 1])) / denom[t]
        w2 = 1 - w0 - w1
        inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
        if not inside.any():
            continue
        rows.append((gy[inside] - 0.5).astype(np.int64))
        cols.append((gx[inside] - 0.5).astype(np.int64))
        tris.append(np.full(int(inside.sum()), t, dtype=np.int64))
        weights.append(np.stack([w0[inside], w1[inside], w2[inside]], axis=1))
    if not rows:
        raise LowPolyError("o atlas de UV ficou vazio")
    return np.concatenate(rows), np.concatenate(cols), np.concatenate(tris), np.concatenate(weights)


def _fill(image: np.ndarray, covered: np.ndarray, reach: int = 16) -> np.ndarray:
    """Extend the painted islands outward so bilinear filtering and mip-maps never pull in the background colour."""
    ndimage = _libraries()[3]
    distance, (iy, ix) = ndimage.distance_transform_edt(~covered, return_indices=True)
    near = (~covered) & (distance <= reach)
    out = image.copy()
    out[near] = image[iy[near], ix[near]]
    return out


def bake(master: tuple[np.ndarray, np.ndarray, np.ndarray], vertices: np.ndarray, faces: np.ndarray, uvs: np.ndarray, normals: np.ndarray,
         size: int, with_normals: bool) -> tuple[Image.Image, Image.Image | None, dict]:
    """Colour (and tangent-space normal) textures of the light mesh, read from the nearest master surface."""
    cKDTree = _libraries()[2].cKDTree
    points, src_normals, src_colors = master
    started = time.monotonic()
    rows, cols, tri, bary = _rasterize(uvs, faces, size)
    corner = faces[tri]  # (N, 3)
    pos = np.einsum("nk,nkd->nd", bary, vertices[corner])
    nrm = np.einsum("nk,nkd->nd", bary, normals[corner])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
    tree = cKDTree(points)
    k = 6
    dist, idx = tree.query(pos, k=k, workers=-1)
    facing = np.einsum("nkd,nd->nk", src_normals[idx], nrm) > 0.2  # ignore the other side of a thin wall
    best = np.where(facing, dist, np.inf).argmin(axis=1)
    best[~facing.any(axis=1)] = 0
    chosen = idx[np.arange(len(idx)), best]
    color = np.empty((size, size, 3), dtype=np.float32)
    color[:] = src_colors[chosen].mean(axis=0)
    covered = np.zeros((size, size), dtype=bool)
    color[rows, cols] = src_colors[chosen]
    covered[rows, cols] = True
    albedo = np.clip(_fill(color, covered), 0, 255).astype(np.uint8)[::-1]  # image row 0 is v = 1
    normal_image = None
    if with_normals:
        t, b = tangent_frame(vertices, faces, uvs, normals)
        frame_t = np.einsum("nk,nkd->nd", bary, t[corner])
        frame_b = np.einsum("nk,nkd->nd", bary, b[corner])
        target = src_normals[chosen]
        tangent_space = np.stack([np.einsum("nd,nd->n", target, frame_t), np.einsum("nd,nd->n", target, frame_b),
                                  np.einsum("nd,nd->n", target, nrm)], axis=1)
        tangent_space /= np.maximum(np.linalg.norm(tangent_space, axis=1, keepdims=True), 1e-12)
        flat = np.empty((size, size, 3), dtype=np.float32)
        flat[:] = (128, 128, 255)
        flat[rows, cols] = (tangent_space * 0.5 + 0.5) * 255
        normal_image = Image.fromarray(np.clip(_fill(flat, covered), 0, 255).astype(np.uint8)[::-1])
    return Image.fromarray(albedo), normal_image, {"texels_painted": int(covered.sum()), "seconds": round(time.monotonic() - started, 2)}


def deviation(master_points: np.ndarray, vertices: np.ndarray, faces: np.ndarray, diagonal: float, samples: int = 40_000) -> dict:
    """How far the light surface sits from the master, as a percentage of the master's bounding-box diagonal."""
    cKDTree = _libraries()[2].cKDTree
    rng = np.random.default_rng(2)
    tri = vertices[faces]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    pick = rng.choice(len(faces), size=samples, p=area / area.sum())
    r = rng.random((samples, 2))
    flip = r.sum(axis=1) > 1
    r[flip] = 1 - r[flip]
    bary = np.stack([1 - r.sum(axis=1), r[:, 0], r[:, 1]], axis=1)
    pts = np.einsum("nk,nkd->nd", bary, tri[pick])
    distance = cKDTree(master_points).query(pts, workers=-1)[0] / max(diagonal, 1e-12) * 100
    return {"mean_pct": round(float(distance.mean()), 4), "p95_pct": round(float(np.percentile(distance, 95)), 4),
            "max_pct": round(float(distance.max()), 4)}


def build_low_poly(master: trimesh.Trimesh, budget: int, texture_size: int = 2048, with_normals: bool = True,
                   log=lambda message: None) -> LowPolyResult:
    """Light, UV-mapped, textured version of ``master`` with at most ``budget`` triangles."""
    if budget < MIN_BUDGET:
        raise LowPolyError(f"o orçamento mínimo é {MIN_BUDGET} triângulos")
    began = time.monotonic()
    source_faces = len(master.faces)
    if source_faces <= budget:
        log(f"O master já tem {source_faces} triângulos (orçamento {budget}); só será remapeado e retexturizado.")
    vertices = np.asarray(master.vertices, dtype=np.float64)
    lo, hi = vertices.min(axis=0), vertices.max(axis=0)
    diagonal = float(np.linalg.norm(hi - lo))

    log(f"Amostrando a superfície do master ({source_faces} triângulos)")
    count = int(min(SAMPLE_CAP, max(SAMPLE_FLOOR, 4 * source_faces)))
    sampled = sample_master(master, count)

    log(f"Simplificando para no máximo {budget} triângulos")
    started = time.monotonic()
    if source_faces > budget:
        low_v, low_f = simplify(vertices, np.asarray(master.faces), budget)
    else:
        low_v, low_f = vertices, np.asarray(master.faces, dtype=np.int64)
    simplify_seconds = round(time.monotonic() - started, 2)
    smooth = vertex_normals(low_v, low_f)

    log("Gerando o atlas de UV")
    started = time.monotonic()
    vmap, new_f, uvs = unwrap(low_v, low_f, smooth, texture_size)
    unwrap_seconds = round(time.monotonic() - started, 2)
    new_v, new_n = low_v[vmap], smooth[vmap]

    log(f"Assando cor{' e normal' if with_normals else ''} em {texture_size}x{texture_size}")
    albedo, normal_map, baked = bake(sampled, new_v, new_f, uvs, new_n, texture_size, with_normals)
    material = trimesh.visual.material.PBRMaterial(baseColorTexture=albedo, normalTexture=normal_map, metallicFactor=0.0,
                                                  roughnessFactor=0.85)
    mesh = trimesh.Trimesh(vertices=new_v, faces=new_f, vertex_normals=new_n, process=False,
                           visual=trimesh.visual.TextureVisuals(uv=uvs, material=material))
    report = {"method": "qem-simplify+xatlas+nearest-surface-bake", "source_triangles": int(source_faces), "budget": int(budget),
              "triangles": int(len(new_f)), "vertices": int(len(new_v)), "texture_size": int(texture_size),
              "normal_map": normal_map is not None, "deviation": deviation(sampled[0], new_v, new_f, diagonal),
              "seconds": {"simplify": simplify_seconds, "unwrap": unwrap_seconds, "bake": baked["seconds"],
                          "total": round(time.monotonic() - began, 2)}}
    log(f"Pronto: {report['triangles']} triângulos, {report['vertices']} vértices, desvio médio {report['deviation']['mean_pct']}% da diagonal")
    return LowPolyResult(mesh=mesh, report=report)
