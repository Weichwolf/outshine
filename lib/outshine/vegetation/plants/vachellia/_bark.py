"""Fissured bark detail shared by the camelthorn and umbrella thorn."""

import numpy as np
from scipy.ndimage import map_coordinates


def bake_bark(noise, fine, grain, patches):
    y, x = np.indices(fine.shape, dtype=np.float32)
    shift = 5.4 * noise((27, 17)) + 2.1 * noise((9, 6))
    ridges = map_coordinates(noise((25, 4)), [y, x + shift], order=1, mode="grid-wrap")
    scales = np.tanh(noise((9, 6)) + 0.31 * ridges)
    fissures = np.exp(-(((ridges + 0.17 * scales) / 0.26) ** 2))
    breaks = np.clip(-noise((2.2, 6)) - 0.75, 0, 1)
    tint = 0.92 + 0.26 * scales - 0.46 * fissures - 0.27 * breaks + 0.08 * patches
    roughness = 0.90 + 0.035 * fissures + 0.015 * grain
    height = 0.0037 * scales - 0.0058 * fissures - 0.0021 * breaks + 0.0004 * fine
    macro = 0.5 + 0.15 * patches
    return tint, roughness, height, macro
