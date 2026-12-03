"""Mineral grains and cohesive surface film on a saline benthic mat."""

import numpy as np

EVAPORITE_MAT = "evaporite microbial mat"
EVAPORITE_MAT_BED = "submerged bed with evaporite mat"
MAT_DETAIL_SCALE = (0.176, 1.13, 0.0018)
MAT_ALBEDO = (0.247, 0.155, 0.079)
MAT_TINT = (0.73, 0.62, 0.46)


def bake_evaporite_mat(noise, fine, grain, patches):
    film = np.tanh(0.65 * noise(26) + 0.29 * patches)
    granules = np.clip(0.84 * grain + 0.25 * fine - 0.88, 0, 1.4)
    hollows = np.clip(-noise(7.5) - 0.38 * film - 0.71, 0, 1.1)
    tint = 0.94 + 0.11 * film + 0.31 * granules - 0.15 * hollows + 0.035 * fine
    roughness = 0.79 - 0.045 * film + 0.10 * granules + 0.024 * fine
    height = 0.00048 * film + 0.00018 * granules - 0.00023 * hollows + 0.000038 * fine
    pigment = 0.43 + 0.17 * patches - 0.14 * granules + 0.09 * hollows
    return tint, roughness, height, pigment
