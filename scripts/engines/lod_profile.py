"""Screen-space QA calibrated to the projected height of the master in each view."""

import numpy as np

if __package__:
    from .city_quality import compare
else:
    from city_quality import compare


VERSION = "0.3.1"
SIZES = (512, 256, 128, 64, 32)
CITY_VIEWS = (("iso_ne", 35, 35), ("iso_se", 125, 35),
              ("iso_sw", 215, 35), ("high_nw", 305, 55))
# Player-visible defects have separate requirements at the intended size of each level.
PROFILES = (
    ((512, 256), {"silhouette_iou": .96, "interior_missing": .022, "color_mae": .085,
                  "dark_patches": .010, "edge_recall": .68, "surface_drift_p95": .022, "projection_miss": .12}),
    ((256, 128), {"silhouette_iou": .945, "interior_missing": .034, "color_mae": .105,
                  "dark_patches": .015, "edge_recall": .56, "coverage_error": .065}),
    ((128, 64), {"silhouette_iou": .93, "interior_missing": .045, "color_mae": .10,
                 "dark_patches": .018, "edge_recall": .48, "coverage_error": .06}),
    ((64, 32), {"silhouette_iou": .87, "interior_missing": .065, "color_mae": .12,
                "dark_patches": .025, "coverage_error": .09}),
)


def projected_height(image):
    rows = np.flatnonzero((image[:, :, 3] > .5).any(axis=1))
    if not len(rows):
        raise ValueError("Master has no screen coverage")
    return int(rows[-1] - rows[0] + 1)


def _sample_axis(image, source_step, axis):
    image = np.moveaxis(image, axis, 0)
    length = len(image)
    count = max(1, round(length / source_step))
    edges = (length - count * source_step) / 2 + np.arange(count + 1) * source_step
    edges = edges.clip(0, length)
    indexes = np.minimum(edges.astype(int), length - 1)
    weights = (edges - indexes).reshape((-1,) + (1,) * (image.ndim - 1))
    summed = np.concatenate((np.zeros_like(image[:1]), image.cumsum(axis=0)), axis=0)
    integral = summed[indexes] + image[indexes] * weights
    sampled = np.diff(integral, axis=0) / np.diff(edges).reshape(weights[:-1].shape)
    return np.moveaxis(sampled, 0, axis)


def at_size(image, height, pixels):
    if height == pixels:
        return image
    premultiplied = image.copy()
    premultiplied[:, :, :3] *= image[:, :, 3:4]
    for axis in (0, 1):
        premultiplied = _sample_axis(premultiplied, height / pixels, axis)
    alpha = premultiplied[:, :, 3:4].clip(0, 1)
    rgb = np.divide(premultiplied[:, :, :3], alpha, out=np.zeros_like(premultiplied[:, :, :3]), where=alpha > 1e-5)
    return np.concatenate((rgb.clip(0, 1), alpha), axis=2)


def screen_scores(master, candidate, category):
    height = projected_height(master)
    result = {}
    for pixels in SIZES:
        source, target = (at_size(frame, height, pixels) for frame in (master, candidate))
        score = compare(source, target, category)
        area = source[:, :, 3].sum()
        score["coverage_error"] = float(abs(target[:, :, 3].sum() - area) / max(area, 1))
        result[str(pixels)] = score
    return result


def screen_concerns(screens, level, drift=None, miss=None):
    sizes, limits = PROFILES[min(level, 3)]
    issues = set()
    for size in sizes:
        for view in screens[str(size)].values():
            for key, limit in limits.items():
                if key in view and ((view[key] < limit) if key == "silhouette_iou" else (view[key] > limit)):
                    issues.add(key)
            if "edge_recall" in limits and any(
                (r["edge_samples"] >= 20 and r["edge_recall"] < limits["edge_recall"])
                or r["silhouette_missing"] > .10 for r in view["regions"].values()
            ):
                issues.add("regional_detail")
    if drift is not None and "surface_drift_p95" in limits and drift > limits["surface_drift_p95"]:
        issues.add("surface_drift_p95")
    if miss is not None and "projection_miss" in limits and miss > limits["projection_miss"]:
        issues.add("projection_miss")
    return sorted(issues), limits, sizes
