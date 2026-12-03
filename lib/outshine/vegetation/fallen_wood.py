"""Fit tapered fallen trunks as rigid axes on the solved ground."""

import numpy as np
import shapely

from outshine.materials.deadwood import FALLEN_WOOD, FRACTURE_WOOD, REMNANT_BARK
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.woodland_stem import broken_tip

LOD_SIDES = 28
BURIAL_M = 0.026


def supported_axis(stations, minimum_height, radius):
    # The lowest line above the sampled envelope at its midpoint can be
    # found among the lines through two samples on opposite halves.
    left, right = stations < 0, stations > 0
    slopes = (minimum_height[right, None] - minimum_height[left]) / (
        stations[right, None] - stations[left]
    )
    rise = slopes.ravel()[:, None] * stations
    base = (minimum_height - rise).max(axis=1)
    best = np.argmin(base)
    axis = base[best] + rise[best]
    gap = axis - minimum_height
    if gap.mean() > 0.82 * radius or gap.max() > max(0.40, radius * 1.85):
        return None
    return axis - BURIAL_M


def fitted_log(sample, domain, xy, bearing, length, radius, seed):
    """Return a mesh and its reserved horizontal footprint, if grounded."""
    rng = np.random.default_rng(seed)
    forward = np.array((np.sin(bearing), np.cos(bearing)))
    right = np.array((forward[1], -forward[0]))
    endpoints = xy + np.array((-0.5, 0.5))[:, None] * length * forward
    footprint = shapely.LineString(endpoints).buffer(radius * 1.42 + 0.16)
    if not domain.covers(footprint):
        return None
    sections = max(12, int(np.ceil(length / 0.32)))
    stations = np.linspace(-0.5, 0.5, sections + 1) * length
    tip = radius * rng.uniform(0.34, 0.69)
    radii = np.linspace(radius, tip, sections + 1)
    side = radii[:, None] * np.linspace(-0.94, 0.94, 9)
    underside = np.sqrt(np.maximum(radii[:, None] ** 2 - side**2, 0))
    probes = xy + stations[:, None, None] * forward + side[..., None] * right
    ground = sample(probes.reshape(-1, 2)).reshape(side.shape)
    if not np.isfinite(ground).all():
        return None
    axis = supported_axis(stations, (ground + underside).max(axis=1), radius)
    if axis is None:
        return None

    mesh = axis_mesh(length, 0, radius, tip, sections, LOD_SIDES)
    vertices = broken_tip(mesh["vertices"], LOD_SIDES, 0.48 * tip, rng)
    rings = vertices[:-2].reshape(-1, LOD_SIDES, 3)
    azimuth = np.linspace(0, 2 * np.pi, LOD_SIDES, endpoint=False)
    phase = rng.uniform(0, 2 * np.pi)
    roll = azimuth[None, :] + 0.074 * np.sin(stations[:, None] * 0.84 + phase)
    ribs = 1 + 0.060 * np.sin(5 * roll + phase) + 0.028 * np.sin(9 * roll - phase)
    flutes = np.maximum(np.cos(4 * roll - phase), 0) ** 14
    rings[..., (0, 2)] *= (ribs - 0.093 * flutes)[..., None]
    rings[0, :, 1] -= radius * rng.uniform(-0.28, 0.48, LOD_SIDES)
    distance = vertices[:, 1] - 0.5 * length
    slope = (axis[-1] - axis[0]) / length
    horizontal = xy + distance[:, None] * forward + vertices[:, :1] * right
    vertices = np.c_[horizontal, vertices[:, 2] + axis[0] + (distance + 0.5 * length) * slope]

    faces = mesh["faces"]
    body, ends = faces[:-2 * LOD_SIDES], faces[-2 * LOD_SIDES:]
    centres = mesh["vertices"][body].mean(axis=1)
    roll = np.arctan2(centres[:, 2], centres[:, 0])
    station = centres[:, 1] / length
    bark = (np.sin(3 * roll + 8 * station) + 0.56 * np.cos(16 * station - roll)) < -1.06
    return footprint, vertices, (
        (FALLEN_WOOD, body[~bark]), (REMNANT_BARK, body[bark]), (FRACTURE_WOOD, ends),
    )
