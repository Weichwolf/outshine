"""Light evaporite crust over fine playa sediment."""

import numpy as np

from outshine.materials.dry_clay import polygon_edge_distance

SALT_CRUST = "saline pan crust"


def bake_salt_crust(rng, fine, grain, warp, moisture, abrasion):
    edge = polygon_edge_distance(rng, fine.shape, warp, 16, warp_strength=2.1)
    stage = np.clip(0.50 - 0.42 * moisture + 0.19 * abrasion, 0, 1)
    ridge = np.exp(-((edge / (1.65 + 2.1 * stage)) ** 2))
    rim = ridge * (0.22 + 0.78 * stage)
    silt = np.clip(0.28 + 0.38 * moisture + 0.17 * abrasion, 0, 0.8)
    tint = 1.04 - 0.27 * silt + 0.15 * rim + 0.055 * grain
    roughness = 0.82 + 0.078 * stage + 0.025 * rim + 0.020 * fine
    height = (0.004 + 0.014 * stage) * ridge + 0.0009 * grain + 0.0004 * fine
    macro = 0.52 + 0.18 * np.tanh(abrasion - 0.56 * moisture)
    return tint, roughness, height, macro
