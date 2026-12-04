"""Procedural desiccation joints, lifted edges and aeolian dust."""

import numpy as np
from scipy.spatial import cKDTree

DRY_CLAY = "dry clay pan"


def polygon_edge_distance(rng, shape, warp, divisions, *, warp_strength):
    size = shape[0]
    grid = np.indices((divisions, divisions)).reshape(2, -1).T
    seeds = (grid + rng.uniform(0.04, 0.96, grid.shape)) * (size / divisions)
    xy = np.moveaxis(np.indices(shape, dtype=np.float32), 0, -1)
    xy = (xy + warp_strength * np.stack(warp, axis=-1)) % size
    distance, indices = cKDTree(seeds, boxsize=size).query(xy, k=6)
    first = seeds[indices[:, :, :1]]
    neighbours = seeds[indices[:, :, 1:]]
    offset = (neighbours - first + size / 2) % size - size / 2
    bisectors = (distance[:, :, 1:] ** 2 - distance[:, :, :1] ** 2) / (
        2 * np.linalg.norm(offset, axis=-1)
    )
    return np.min(bisectors, axis=-1)


def bake_dry_clay(rng, fine, grain, abrasion, warp, dust, patina):
    edge = polygon_edge_distance(rng, fine.shape, warp, 16, warp_strength=3.2)
    thickness = 0.95 + 0.35 * np.tanh(abrasion)
    dust = np.clip(0.28 + 0.35 * dust, 0, 0.87)
    joint = np.exp(-((edge / thickness) ** 2)) * (1 - 0.73 * dust)
    rim = np.exp(-(((edge - 2.1) / 1.2) ** 2)) * (1 - dust)
    tint = 1.0 - 0.33 * joint + 0.045 * rim - 0.081 * dust
    tint += 0.031 * np.tanh(abrasion) + 0.027 * grain
    roughness = 0.92 + 0.032 * joint - 0.033 * dust + 0.016 * grain
    height = -0.0039 * joint + 0.0012 * rim + 0.00033 * grain + 0.00022 * fine
    macro = 0.5 + 0.11 * np.tanh(patina)
    return tint, roughness, height, macro
