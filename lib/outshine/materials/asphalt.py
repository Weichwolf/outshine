"""Binder, exposed aggregate and maintenance cuts on paved surfaces."""

import numpy as np

from .mineral_finishes import ASPHALT_SCALE_M, MINERAL_FINISHES


def _weathered_course(noise, pitch, patches):
    """Expose coarse stone in worn areas and seal intermittent connected fissures."""
    oxidation = np.tanh(0.86 * noise(35) + 0.48 * patches)
    erosion = noise(2)
    worn = np.clip(0.48 + 0.54 * oxidation + 0.18 * erosion, 0, 1)
    exposed = np.clip(patches + 0.48 * erosion - 0.42, 0, 1) * worn
    finish = 0.48 + 0.16 * oxidation + 0.17 * exposed + 0.046 * noise(1.3)
    # Convert the folded field to metres near its zero contours.
    field = noise(18) + 0.16 * noise(4) + 0.05 * noise(1.2)
    dx, dy = (np.roll(field, 1, axis) - np.roll(field, -1, axis) for axis in (0, 1))
    distance = 2 * pitch * np.abs(field) / np.maximum(np.hypot(dx, dy), 0.01)
    seal = np.clip(0.5 + (0.028 - distance) / pitch, 0, 1)
    return finish - 0.48 * seal * worn


def _resurfacing(rng, noise, span, patches):
    """Periodic signed distances to rectangular saw cuts, in metres."""
    size = len(patches)
    y_axis, x_axis = (np.arange(n) * (span / size) for n in patches.shape)
    weathering = np.tanh(0.5 * patches + 0.65 * noise(35))
    edge_wear = 0.045 * noise(1.3) + 0.11 * noise(4)
    finish = _weathered_course(noise, span / size, patches)
    max_wear = max(0., -edge_wear.min())
    for _ in range(8):
        cx, cy = rng.uniform(0, span, 2)
        angle = rng.uniform(0, np.pi)
        length, width = rng.uniform(0.55, 1.85), rng.uniform(0.28, 0.84)
        age = rng.uniform()
        # Outside the wider of the seal and infill bands both weights
        # vanish. Expand in cut space before projecting onto the tile axes.
        feather = span / size + age * 0.11
        margin = max(0.07, 0.5 * feather) + (0.24 + age) * max_wear
        cosine, sine = np.cos(angle), np.sin(angle)
        dx = (x_axis - cx + span / 2) % span - span / 2
        dy = (y_axis - cy + span / 2) % span - span / 2
        cols = np.flatnonzero(abs(dx) <= abs(cosine) * (length + margin) + abs(sine) * (width + margin))
        rows = np.flatnonzero(abs(dy) <= abs(sine) * (length + margin) + abs(cosine) * (width + margin))
        region = np.ix_(rows, cols)
        x, y = dx[cols], dy[rows, None]
        u = x * cosine + y * sine
        v = y * cosine - x * sine
        cut = np.maximum(np.abs(u) - length, np.abs(v) - width)
        edge = cut + (0.24 + age) * edge_wear[region]
        infill = np.clip(0.5 - edge / feather, 0, 1)
        seal = np.clip(1 - np.abs(edge) / 0.07, 0, 1)
        binder = 0.12 + 0.24 * age + (0.05 + 0.10 * age) * weathering[region]
        current = finish[region]
        current += (binder - current) * infill - (0.31 - 0.13 * age) * seal
        finish[region] = current
    return finish


def bake_asphalt(rng, noise, fine, grain, patches):
    finish = MINERAL_FINISHES["asphalt"]
    exposure = np.tanh(0.61 * patches + 0.42 * noise(4))
    stone = np.clip(fine + 0.25 * grain - 0.48, 0, 1.7)
    pores = np.clip(-fine - 1.1, 0, 1.2)
    fracture = noise(44) + 0.12 * patches + 0.043 * noise(3) + 0.017 * fine
    crack = np.clip(1 - np.abs(fracture) / 0.055, 0, 1) * np.clip(noise(31) + 0.2, 0, 1)
    ravel = np.clip(exposure + 0.3 * noise(2.5) - 0.25, 0, 1)
    tint = (
        0.92
        + 0.085 * exposure
        + ravel * (0.23 * stone - 0.18 * pores)
        + 0.39 * stone
        - 0.26 * pores
        + 0.077 * grain
        - 0.65 * crack
    )
    roughness = (
        finish.reference_roughness
        - 0.074 * stone
        + 0.046 * pores
        + 0.062 * ravel
        + 0.09 * crack
    )
    height = 0.0012 * stone - 0.0016 * pores + 0.00046 * grain - 0.003 * crack
    height *= 1 + 0.65 * ravel
    return tint, roughness, height, _resurfacing(rng, noise, finish.scale_m[1], patches)


def pavement_paint(asphalt):
    """A thin coating follows the aggregate and wears through on high stones."""
    grain, roughness, relief, age = np.moveaxis(asphalt, -1, 0)
    peaks = np.clip((relief - 0.54) * 12 + (age - 0.45) * 1.8, 0, 1)
    voids = np.clip((0.44 - relief) * 14, 0, 1)
    exposed = np.maximum(peaks, voids)
    coat = np.empty_like(asphalt)
    coat[..., 0] = (0.46 + 0.09 * (grain - 0.5)) * (1 - 0.82 * exposed)
    coat[..., 1] = 0.69 + (roughness - 0.69) * exposed
    coat[..., 2] = relief + 0.0006 / ASPHALT_SCALE_M[2] * (1 - exposed)
    coat[..., 3] = 1 - age
    return np.clip(coat, 0, 1)


ROADSIDE_SPAN_M = 1.92


def bake_roadside(noise, fine, grain, patches):
    """Loose chippings and dark binder fragments in windrows of mineral dust."""
    pitch = ROADSIDE_SPAN_M / len(fine)
    fines = np.tanh(0.72 * patches + 0.48 * noise(0.13 / pitch))
    chips = np.clip(1.7 * (grain + 0.35 * fines + 0.25 * fine - 0.83), 0, 1)
    binder = np.clip(1.25 * (noise(0.010 / pitch) - 0.96), 0, 1) * (1 - chips)
    dust = 0.90 + 0.16 * fines + 0.09 * fine
    tint = dust + (1.53 - dust) * chips + (0.31 - dust) * binder
    roughness = 0.94 - 0.19 * chips - 0.11 * binder
    height = 0.00042 * fine + 0.0014 * fines + 0.0056 * chips + 0.0028 * binder
    coverage = 0.5 + 0.59 * fines + 0.43 * chips - 0.28 * binder
    return tint, roughness, height, coverage
