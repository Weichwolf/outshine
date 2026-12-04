"""Scots pine foliage and bark from weathered basal plates to thin upper flakes."""

import numpy as np
from scipy.ndimage import map_coordinates

from outshine.materials.plant import PlantMaterial, conifer_shoot

SPECIES = "Scots pine"
FOLIAGE = f"{SPECIES} foliage"
CROWN = f"{SPECIES} shoot canopy"
BARK = f"{SPECIES} bark"
UPPER_BARK = f"{SPECIES} upper bark"


def bark_transition(vertices, length, *, base_z=0.0, scale=1.0):
    fraction = (np.asarray(vertices)[:, 2] - base_z) / (length * scale)
    onset = 0.20 if length < 9.0 else 0.32
    return np.clip((fraction - onset) / 0.36, 0, 1).astype("f4")


def lower_bark(noise, fine, grain, patches):
    y, x = np.indices(fine.shape, dtype=np.float32)
    drift = 10.5 * noise((57, 19)) + 5.2 * noise((18, 8))
    channels = map_coordinates(
        noise((68, 16)), [y, x + drift], order=1, mode="grid-wrap",
    )
    ribs = noise((29, 13))
    seam = channels + 0.40 * ribs + 0.10 * noise((8, 3.6))
    fissure = np.clip(1 - abs(seam) / 0.27, 0, 1) ** 1.15
    fissure *= np.clip(0.72 + 0.22 * noise((36, 13)) + 0.11 * grain, 0.36, 1)
    shoulders = np.exp(-((abs(seam) - 0.29) / 0.17) ** 2) * (1 - fissure)
    flakes = noise((14, 13)) + 0.48 * noise((7.2, 6.6))
    scale_edges = np.exp(-((flakes / 0.17) ** 2)) * (1 - fissure)
    scale_top = np.tanh(1.7 * flakes) * (1 - fissure)
    patina = np.tanh(0.64 * noise((43, 8)) + 0.48 * patches)
    tint = (
        0.93 - 0.55 * fissure - 0.19 * scale_edges
        + 0.17 * shoulders + 0.21 * scale_top + 0.19 * patina + 0.052 * fine
    )
    roughness = 0.88 + 0.055 * fissure + 0.028 * patina + 0.024 * grain
    height = (
        0.0028 * shoulders + 0.0044 * scale_top - 0.0175 * fissure
        - 0.0026 * scale_edges + 0.00048 * grain + 0.00030 * fine
    )
    return tint, roughness, height, 0.48 + 0.16 * patina


def upper_bark(noise, fine, grain, patches):
    flakes = noise((6.5, 10)) + 0.42 * noise((3.9, 5.5))
    rim = np.exp(-((flakes / 0.17) ** 2))
    lift = np.tanh(1.9 * flakes)
    thin_fibre = np.tanh(noise((6.0, 2.0)))
    exposed = np.tanh(0.65 * noise((29, 12)) + 0.46 * patches)
    tint = 0.96 + 0.17 * lift + 0.19 * exposed - 0.24 * rim + 0.048 * fine
    roughness = 0.81 + 0.041 * rim + 0.028 * exposed + 0.021 * grain
    height = 0.0016 * lift - 0.0019 * rim + 0.00038 * thin_fibre + 0.00021 * fine
    return tint, roughness, height, 0.49 + 0.19 * exposed


MATERIALS = {
    BARK: PlantMaterial(
        (0.128, 0.095, 0.076), 0.90,
        detail=BARK, detail_scale=(1.22, 11.7, 0.046),
        bake_detail=lower_bark, detail_seed=42071, blend_to=UPPER_BARK,
    ),
    UPPER_BARK: PlantMaterial(
        (0.207, 0.105, 0.058), 0.84,
        detail=UPPER_BARK, detail_scale=(0.57, 7.6, 0.011),
        bake_detail=upper_bark, detail_seed=17437,
    ),
    FOLIAGE: PlantMaterial((0.06, 0.126, 0.073), 0.64, transmission=0.16),
}
MATERIALS[CROWN] = conifer_shoot(MATERIALS[FOLIAGE])
