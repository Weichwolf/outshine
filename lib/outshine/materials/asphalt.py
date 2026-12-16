"""Binder, exposed aggregate and maintenance cuts on paved surfaces."""

import numpy as np

from .mineral_finishes import MINERAL_FINISHES


def _resurfacing(rng, noise, span, patches):
    """Periodic signed distances to rectangular saw cuts, in metres."""
    size = len(patches)
    y, x = np.indices(patches.shape) * (span / size)
    weathering = np.tanh(0.5 * patches + 0.65 * noise(35))
    edge_wear = 0.035 * noise(1.3) + 0.065 * noise(4)
    finish = 0.54 + 0.15 * weathering + 0.055 * noise(2.5)
    for _ in range(8):
        cx, cy = rng.uniform(0, span, 2)
        angle = rng.uniform(0, np.pi)
        dx = (x - cx + span / 2) % span - span / 2
        dy = (y - cy + span / 2) % span - span / 2
        u = dx * np.cos(angle) + dy * np.sin(angle)
        v = dy * np.cos(angle) - dx * np.sin(angle)
        cut = np.maximum(
            np.abs(u) - rng.uniform(0.6, 2.6),
            np.abs(v) - rng.uniform(0.25, 0.95),
        )
        age = rng.uniform()
        edge = cut + (0.24 + age) * edge_wear
        infill = np.clip(0.5 - edge / (span / size + age * 0.11), 0, 1)
        seal = np.clip(1 - np.abs(edge) / 0.07, 0, 1)
        binder = 0.15 + 0.29 * age + 0.06 * weathering
        finish += (binder - finish) * infill - (0.24 - 0.13 * age) * seal
    return finish


def bake_asphalt(rng, noise, fine, grain, patches):
    finish = MINERAL_FINISHES["asphalt"]
    exposure = np.tanh(0.61 * patches + 0.42 * noise(4))
    stone = np.clip(fine + 0.25 * grain - 0.48, 0, 1.7)
    pores = np.clip(-fine - 1.1, 0, 1.2)
    fracture = noise(44) + 0.12 * patches + 0.043 * noise(3) + 0.017 * fine
    crack = np.clip(1 - np.abs(fracture) / 0.055, 0, 1) * np.clip(noise(31) + 0.2, 0, 1)
    tint = (
        0.92
        + 0.12 * exposure
        + 0.39 * stone
        - 0.26 * pores
        + 0.077 * grain
        - 0.65 * crack
    )
    roughness = (
        finish.reference_roughness
        - 0.074 * stone
        + 0.046 * pores
        + 0.038 * exposure
        + 0.09 * crack
    )
    height = 0.0012 * stone - 0.0016 * pores + 0.00046 * grain - 0.003 * crack
    return tint, roughness, height, _resurfacing(rng, noise, finish.scale_m[1], patches)
