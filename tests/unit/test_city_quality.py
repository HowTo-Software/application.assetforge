import numpy as np

from scripts.engines.city_quality import compare, concerns
from scripts.engines.lod_profile import SIZES, screen_concerns, screen_scores


def test_intact_silhouette_does_not_hide_baking_or_surface_damage():
    master = np.zeros((64, 64, 4), dtype=np.float32)
    master[8:56, 8:56] = (0.7, 0.6, 0.4, 1)
    master[26:34, 35:45, :3] = 0.25
    clean, _ = concerns([compare(master, master, "vehicle")], 0, 0, 0)
    assert not clean

    damaged = master.copy()
    damaged[20:42, 12:34, :3] = 0
    damaged[37:44, 34:41, 3] = 0
    view = compare(master, damaged, "vehicle")
    assert view["silhouette_iou"] > 0.96
    assert view["interior_missing"] > 0
    assert "wheels" in view["regions"]
    issues, _ = concerns([view], 0.04, 0.2, 0)
    assert {"dark_patches", "color_mae", "surface_drift_p95", "projection_miss"} <= set(issues)


def test_city_profile_preserves_large_features_at_all_projected_sizes():
    master = np.zeros((560, 560, 4), dtype=np.float32)
    master[24:536, 24:536, 3] = 1
    master[24:536, 24:536, :3] = (.3 + .4 * (np.arange(512) % 2))[None, :, None]
    blurred = master.copy()
    blurred[24:536, 24:536, :3] = .5
    far = screen_scores(master, blurred, "building")
    assert list(map(int, far)) == list(SIZES)
    screens = {size: {"city": value} for size, value in far.items()}
    assert "color_mae" in screen_concerns(screens, 0)[0]
    assert screen_concerns(screens, 3)[0] == []
    blurred[:, 320:, 3] = 0
    damaged = {size: {"city": value} for size, value in screen_scores(master, blurred, "building").items()}
    assert all("silhouette_iou" in screen_concerns(damaged, lod)[0] for lod in range(4))
