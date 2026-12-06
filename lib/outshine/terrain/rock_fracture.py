"""Seeded rock discontinuities with bounded recession slopes."""

import numpy as np

from outshine.water.shore_grade import smoothstep


def cliff_marks(stations, seed):
    code = stations.astype(np.uint32) ^ np.uint32(seed & 0xFFFFFFFF)
    code = (code ^ (code >> 16)) * np.uint32(0x7FEB352D)
    return (code ^ (code >> 15)) / 2**32


def bed_recess(elevation, lateral_wear, spacing, depth_ratio, seed):
    cell = np.floor(elevation / spacing).astype(np.int64)
    planes = cell[:, None] + [-1, 0, 1, 2]
    heights = spacing * (planes + 0.62 * (cliff_marks(planes, seed) - 0.5))
    interval = np.count_nonzero(heights <= elevation[:, None], axis=1) - 1
    lo = np.take_along_axis(heights, interval[:, None], axis=1)[:, 0]
    hi = np.take_along_axis(heights, interval[:, None] + 1, axis=1)[:, 0]
    bed = cell + interval - 1
    thickness = hi - lo
    phase = (elevation - lo) / thickness
    mark = cliff_marks(bed, seed ^ 0x1547)
    centre = 0.27 + 0.44 * cliff_marks(bed, seed ^ 0xA053)
    width = 0.13 + 0.11 * mark
    inside = 0.22 * width
    recess = 1 - smoothstep(np.clip((abs(phase - centre) - inside) / (width - inside), 0, 1))
    wear = smoothstep(np.clip((lateral_wear + 0.18 * (mark - 0.5) - 0.43) / (0.79 - 0.43), 0, 1))
    # The maximum vertical derivative is 1.5 times depth_ratio, even in the thinnest bed.
    return -depth_ratio * thickness * (width - inside) * wear * recess
