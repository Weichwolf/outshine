"""Unconsolidated carbonate mud with fine grains and scattered aggregates."""

import numpy as np

from ..recipe import Substrate

MICRITE = Substrate((0.425, 0.386, 0.320), 0.89, 0.32)
MICRITE_SURFACE = "submerged carbonate mud"
MICRITE_BED = "sediment with carbonate mud"
MICRITE_DETAIL_SCALE = (0.58, 11.7, 0.009)


def bake_micrite(noise, fine, grain, patches):
    sediment = np.tanh(0.70 * noise(19) + 0.31 * patches)
    aggregates = np.clip(0.77 * noise(5.7) + 0.29 * grain - 1.06, 0, 1.25)
    organics = np.clip(0.63 * noise(22) + 0.42 * noise(43) - 0.33, 0, 1.2)
    tint = 1.01 + 0.075 * sediment + 0.16 * aggregates - 0.23 * organics + 0.033 * grain
    roughness = MICRITE.roughness + 0.027 * sediment - 0.055 * aggregates + 0.020 * organics
    height = 0.00038 * sediment + 0.0027 * aggregates + 0.00013 * grain + 0.000045 * fine
    macro = 0.54 + 0.18 * sediment - 0.15 * organics
    return tint, roughness, height, macro
