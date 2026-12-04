"""Filtered forest crown, opening and stand structure for distant terrain."""

import numpy as np
from scipy.ndimage import gaussian_filter

CANOPY_DETAIL = "regional canopy"
CANOPY_TILE_M = 768.0
CANOPY_MACRO_M = 1937.0
CANOPY_HEIGHT_M = 1.4
CANOPY_WARP_STRETCH = 192.0


def bake_canopy(rng, size, noise):
    """Stamp overlapping crowns with patch-dependent density and size."""
    pitch = CANOPY_TILE_M / size
    stands = np.tanh(0.80 * noise(25) + 0.35 * noise(9))
    candidates = rng.uniform(0, size, (int(0.031 * CANOPY_TILE_M**2), 2))
    stand = stands[tuple(candidates.astype(int).T)]
    retained = rng.random(len(stand)) < (0.63 + 0.30 * stand)
    stand = stand[retained]
    centres = candidates[retained]
    radius = np.clip(rng.lognormal(np.log(4.0), 0.31, len(stand)), 1.9, 8.0)
    radius *= (1 + 0.15 * stand) / pitch
    aspect = rng.uniform(0.71, 1.0, len(stand))
    angle = rng.uniform(0, 2 * np.pi, len(stand))
    height = rng.uniform(0.64, 1.03, len(stand)) + 0.12 * stand
    crown = np.zeros((size, size), dtype=np.float32)
    for (y, x), r, a, c, s, h in zip(
        centres, radius, aspect, np.cos(angle), np.sin(angle), height, strict=True,
    ):
        rows = np.arange(int(np.floor(y - r)), int(np.ceil(y + r)))
        cols = np.arange(int(np.floor(x - r)), int(np.ceil(x + r)))
        dy, dx = (rows + 0.5 - y)[:, None], (cols + 0.5 - x)[None, :]
        across = (c * dx + s * dy) / r
        along = (c * dy - s * dx) / (r * a)
        support = np.maximum(1 - across**2 - along**2, 0)
        lobe = h * support**2 * (3 - 2 * support)
        cell = np.ix_(rows % size, cols % size)
        crown[cell] = np.maximum(crown[cell], lobe)

    filtered = gaussian_filter(crown, 0.60, mode="wrap")
    closure = np.clip(2.8 * filtered, 0, 1)
    tint = 0.96 + 0.29 * (closure - closure.mean()) + 0.065 * stands + 0.022 * noise(2.4)
    roughness = 0.92 - 0.060 * closure
    relief = 0.46 * (filtered - filtered.mean())
    macro = 0.5 + 0.18 * np.tanh(0.78 * noise(8) + 0.22 * noise(22))
    return tint, roughness, relief, macro
