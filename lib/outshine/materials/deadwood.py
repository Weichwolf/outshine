"""Procedural grey weathered fibres, residual bark and exposed fracture faces."""

import numpy as np

from outshine.materials.plant import PlantMaterial

WEATHERED_WOOD = "weathered stump wood"
REMNANT_BARK = "stump remnant bark"
FRACTURE_WOOD = "stump fracture wood"
FALLEN_WOOD = "weathered fallen wood"


def worn_fibres(noise, fine, grain, patches):
    fibres = noise((36, 5)) + 0.48 * noise((92, 12))
    splits = np.exp(-((fibres / 0.105) ** 2))
    tint = 0.94 + 0.20 * fibres - 0.24 * splits + 0.15 * patches + 0.065 * fine
    relief = 0.0044 * fibres - 0.0039 * splits + 0.00062 * fine
    return tint, 0.91 + 0.034 * grain, relief, 0.45 + 0.21 * patches


def fallen_grain(noise, fine, grain, patches):
    # Coarse longitudinal fibres come from the log mesh in its own frame.
    relief = 0.0008 * fine + 0.0011 * noise(24)
    tint = 0.96 + 0.082 * patches + 0.065 * fine + 0.085 * grain
    return tint, 0.93 + 0.024 * grain, relief, 0.50 + 0.12 * patches


MATERIALS = {
    WEATHERED_WOOD: PlantMaterial(
        (0.34, 0.318, 0.294), 0.94, detail=WEATHERED_WOOD,
        bake_detail=worn_fibres, detail_seed=24409, relief=0.72, smooth=True,
    ),
    REMNANT_BARK: PlantMaterial((0.132, 0.102, 0.074), 0.96, detail=WEATHERED_WOOD, smooth=True),
    FRACTURE_WOOD: PlantMaterial((0.24, 0.206, 0.167), 0.96, detail=WEATHERED_WOOD),
    FALLEN_WOOD: PlantMaterial(
        (0.31, 0.289, 0.266), 0.94, detail=FALLEN_WOOD,
        bake_detail=fallen_grain, detail_seed=28423, relief=0.68, smooth=True,
    ),
}
