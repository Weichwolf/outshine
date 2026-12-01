"""Procedural needle duff and small woody fragments on shaded forest floors."""

import numpy as np

from outshine.materials.cypress_litter import deposit

NEEDLE_LITTER = "coastal needle litter"
NEEDLE_FLOOR = "forest floor with needle litter"
NEEDLE_TRAIL = "unpaved path with needle litter"
NEEDLE_LITTER_SPAN_M = 1.08


def bake_needle_litter(rng, fine, grain, humus, drift):
    size = len(fine)
    pitch = NEEDLE_LITTER_SPAN_M / size
    dark = np.clip(0.46 + 0.32 * humus + 0.11 * grain, 0, 1)
    tint = 1.21 - 0.43 * dark + 0.12 * drift + 0.043 * fine
    roughness = 0.94 - 0.09 * dark + 0.021 * grain
    height = 0.00028 * fine + 0.0011 * humus + 0.0016 * drift

    sites = rng.uniform(0, size, (round(NEEDLE_LITTER_SPAN_M**2 * 8200), 2))
    x, y = sites.astype(int).T
    active = rng.random(len(sites)) < np.clip(0.66 + 0.29 * drift[y, x], 0.26, 0.98)
    for origin in sites[active]:
        angle = rng.uniform(0, 2 * np.pi)
        length = rng.uniform(0.011, 0.033)
        deposit(
            tint,
            roughness,
            height,
            origin,
            (np.cos(angle), np.sin(angle)),
            length / pitch,
            rng.uniform(0.0013, 0.0026) / pitch,
            rng.uniform(0.78, 1.96),
            rng.uniform(0.0010, 0.0028),
        )

    for origin in rng.uniform(0, size, (round(NEEDLE_LITTER_SPAN_M**2 * 64), 2)):
        angle = rng.uniform(0, 2 * np.pi)
        deposit(
            tint,
            roughness,
            height,
            origin,
            (np.cos(angle), np.sin(angle)),
            rng.uniform(0.031, 0.085) / pitch,
            rng.uniform(0.003, 0.009) / pitch,
            rng.uniform(0.67, 1.22),
            rng.uniform(0.0025, 0.0064),
        )
    macro = np.clip(0.44 + 0.25 * drift - 0.19 * dark, 0, 1)
    return tint, roughness, height, macro
