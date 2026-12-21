"""Bake a repeating layer of decaying broadleaves over humus and moss."""

import numpy as np
from scipy.ndimage import gaussian_filter

LEAF_LITTER_DETAIL = "leaf litter"
WOODLAND_RELIEF = "woodland soil relief"
WOODLAND_RELIEF_SPAN_M = 37.1
FALLEN_LEAF_SURFACES = {
    "dark fallen leaves": ((0.074, 0.043, 0.024), 0.91),
    "brown fallen leaves": ((0.132, 0.076, 0.038), 0.86),
    "tan fallen leaves": ((0.210, 0.142, 0.075), 0.79),
}


def woodland_relief_texels():
    """Pack metre heights of humus banks and intervening hollows in red."""
    size = 512
    pitch = WOODLAND_RELIEF_SPAN_M / size
    rng = np.random.default_rng(0x22A9)
    deposits = gaussian_filter(
        rng.standard_normal((size, size)), 0.32 / pitch, mode="wrap"
    )
    hollows = gaussian_filter(
        rng.standard_normal((size, size)), 0.79 / pitch, mode="wrap"
    )
    berms = np.tanh(deposits / deposits.std())
    hollows = np.maximum(np.tanh(hollows / hollows.std()) - 0.18, 0.0)
    height = 0.048 * berms - 0.030 * hollows
    texels = np.zeros((size, size, 4), dtype="f4")
    texels[..., 0] = height
    texels[..., 3] = 1.0
    return texels


def bake_litter(rng, fine, grain, humus, moss_field, deposition, span_m):
    size = fine.shape[0]
    pitch = span_m / size
    tint = 0.63 + 0.10 * humus + 0.055 * grain
    moss = np.clip(0.47 + 0.27 * moss_field + 0.10 * grain, 0.0, 1.0)
    tint += 0.29 * moss
    roughness = 0.94 - 0.11 * moss + 0.018 * fine
    height = 0.00038 * fine + 0.0012 * humus + 0.0014 * moss
    # Sample overlapping deposits at 0.005 m/texel on the current 512 texel atlas.
    seeds = rng.uniform(0, size, (round(span_m**2 * 610), 2))
    chance = np.clip(0.64 + 0.25 * deposition, 0.20, 0.94)
    x, y = seeds.astype(int).T
    seeds = seeds[rng.random(len(seeds)) < chance[y, x]]
    # Draw in deposit order so batching preserves the random stream.
    draws = rng.uniform(
        (0.035, 0.40, 0., -1., 0.83, 0.0020, 0.68),
        (0.117, 0.64, 2 * np.pi, 1., 1.64, 0.0053, 0.84),
        (len(seeds), 7),
    )
    for first in range(0, len(seeds), 256):
        batch = slice(first, first + 256)
        _deposit(seeds[batch], draws[batch], pitch, grain, tint, roughness, height, moss)
    return tint, roughness, height, moss


def _deposit(seeds, draws, pitch, grain, tint, roughness, height, moss):
    """Rasterize oriented leaf bounds, then composite only covered texels."""
    size = len(grain)
    x, y = seeds.T
    length, ratio, angle, phase, decay, curl, finish = draws.T
    length = length / pitch
    width = length * ratio
    ca, sa = np.cos(angle), np.sin(angle)
    # The edge filter reaches 0.4 texels beyond either local half-axis.
    along, across = length * 0.5 + 0.4, width * 0.5 + 0.4
    dx = abs(ca) * along + abs(sa) * across
    dy = abs(sa) * along + abs(ca) * across
    left = np.ceil(x - dx - 0.5).astype(int)
    bottom = np.ceil(y - dy - 0.5).astype(int)
    columns = np.floor(x + dx + 0.5).astype(int) - left
    rows = np.floor(y + dy + 0.5).astype(int) - bottom
    counts = columns * rows
    leaf = np.repeat(np.arange(len(seeds)), counts)
    offset = np.arange(len(leaf)) - (np.cumsum(counts) - counts)[leaf]
    row, column = np.divmod(offset, columns[leaf])
    column += left[leaf]
    row += bottom[leaf]
    east, north = column + 0.5 - x[leaf], row + 0.5 - y[leaf]
    u = (ca[leaf] * east + sa[leaf] * north) / length[leaf] + 0.5
    v = (-sa[leaf] * east + ca[leaf] * north) / (0.5 * width[leaf])
    profile = np.sin(np.pi * np.clip(u, 0, 1)) ** 0.85
    lobes = 0.90 + 0.10 * np.sin(8 * np.pi * u + phase[leaf])
    edge = np.minimum(
        np.minimum(u, 1 - u) * length[leaf], (profile * lobes - abs(v)) * width[leaf] * 0.5
    )
    active = edge > -0.4
    pixels = (row[active] % size) * size + column[active] % size
    leaf = leaf[active]
    coverage = np.minimum(edge[active] + 0.4, 1)
    rib = np.exp(-18 * np.abs(v[active]))
    pigment = decay[leaf] + 0.075 * grain.flat[pixels] + 0.06 * rib
    curled = curl[leaf] * (0.38 + 0.62 * profile[active]) + 0.00065 * rib
    # At each texel preserve the order of overlapping leaves across the seam.
    if not len(pixels):
        return
    order = pixels.argsort(kind="stable")
    sorted_pixels = pixels[order]
    starts = np.flatnonzero(np.r_[True, sorted_pixels[1:] != sorted_pixels[:-1]])
    ends = np.r_[starts[1:], len(order)]
    while len(starts):
        i = order[starts]
        region = np.divmod(pixels[i], size)
        weight = coverage[i]
        tint[region] += weight * (pigment[i] - tint[region])
        roughness[region] += weight * (finish[leaf[i]] - roughness[region])
        height[region] += weight * (np.maximum(curled[i], height[region]) - height[region])
        moss[region] *= 1 - weight
        starts += 1
        more = starts < ends
        starts, ends = starts[more], ends[more]
