"""Metric relief of exposed Posidonia rhizomes partly buried in sediment."""

import numpy as np
from scipy.ndimage import gaussian_filter

MATTE_BED = "submerged bed with posidonia matte"
DEAD_MATTE = "posidonia dead matte"
MATTE_SPAN_M = 1.92


def _rhizome_relief(rng, size, sediment):
    pitch = MATTE_SPAN_M / size
    relief = np.zeros((size, size))
    for _ in range(1480):
        x, y = rng.uniform(0, size, 2)
        length = rng.uniform(0.025, 0.125)
        radius = rng.uniform(0.004, 0.011)
        angle = rng.uniform(0, np.pi)
        bend = rng.uniform(-0.012, 0.012)
        h = rng.uniform(0.004, 0.016)
        reach = (length / 2 + radius + abs(bend)) / pitch
        cols = np.arange(np.floor(x - reach), np.ceil(x + reach), dtype=int)
        rows = np.arange(np.floor(y - reach), np.ceil(y + reach), dtype=int)
        dx, dy = (cols[None, :] - x) * pitch, (rows[:, None] - y) * pitch
        c, s = np.cos(angle), np.sin(angle)
        along, across = c * dx + s * dy, -s * dx + c * dy
        t = np.clip(2 * along / length, -1, 1)
        round_end = along - t * (length / 2)
        distance = np.hypot(round_end, across - bend * (1 - t**2))
        section = np.sqrt(np.clip(1 - (distance / radius) ** 2, 0, 1))
        index = np.ix_(rows % size, cols % size)
        # Raised sheaths break up each ridge along the rhizome.
        sheaths = 0.85 + 0.15 * np.cos(2 * np.pi * along / 0.012)
        raised = h * section * sheaths - sediment[index]
        relief[index] = np.maximum(relief[index], raised)
    return relief


def bake_matte(rng, fine, grain, patches):
    size = len(fine)
    deposit = gaussian_filter(rng.standard_normal((size, size)), 32, mode="wrap")
    deposit = np.tanh(deposit / deposit.std() + 0.26 * patches)
    pockets = np.clip((deposit - 0.06) / 0.75, 0, 1)
    pockets *= pockets * (3 - 2 * pockets)
    sediment = np.clip(0.005 + 0.010 * pockets + 0.0011 * patches, 0.001, 0.018)
    ridges = _rhizome_relief(rng, size, sediment)
    exposed = np.clip(ridges / 0.004, 0, 1)
    tint = 0.91 + 0.70 * pockets + 0.042 * grain - 0.40 * exposed
    roughness = 0.89 + 0.045 * pockets - 0.10 * exposed + 0.019 * patches
    height = ridges + sediment - 0.027 * pockets + 0.00040 * fine
    broad = 0.43 + 0.34 * pockets - 0.10 * exposed
    return tint, roughness, height, broad
