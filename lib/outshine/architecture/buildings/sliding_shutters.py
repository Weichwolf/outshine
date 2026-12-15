"""Paired sliding timber screens on exposed residential window bays."""

from functools import lru_cache
from zlib import crc32

import numpy as np


@lru_cache(maxsize=16)
def _sun_samples(latitude):
    """Sample direct incidence at equinox and both solstices in local solar time."""
    lat = np.radians(latitude)
    declination = np.radians([-23.44, 0, 23.44])
    # Symmetric morning and afternoon samples at 08:00 and 16:00 plus noon.
    east = np.cos(declination) * np.sin(np.pi / 3)
    radial = np.cos(declination) * np.array([[0.5], [1.0]])
    north = np.cos(lat) * np.sin(declination) - np.sin(lat) * radial
    up = np.sin(lat) * np.sin(declination) + np.cos(lat) * radial
    horizontal = np.stack((east * np.array([[1], [0]]), north), axis=-1)
    return horizontal[up > 0]


def solar_exposure(latitude, normal):
    return (_sun_samples(latitude) @ [abs(normal[0]), normal[1]]).max(initial=0)


@lru_cache(maxsize=128)
def shutter_parts(width, height, opening):
    from .facade import members

    half = width / 2
    centre = half * opening
    leaves = np.array([[-half - centre, -centre], [centre, centre + half]])
    track = members(
        [[-width, width]], [[0, 0.045], [height, height + 0.055]], -0.01, 0.11
    )
    rails = members(leaves, [[0.045, 0.10], [height - 0.055, height]], 0.03, 0.085)
    count = max(3, round(half / 0.10))
    pitch = half / count
    starts = (leaves[:, :1] + np.arange(count) * pitch).ravel()
    slats = members(
        starts[:, None] + pitch * np.array([0.10, 0.90]),
        [[0.10, height - 0.055]],
        0.04,
        0.075,
    )
    return (
        ("painted iron", *track),
        ("timber louvre", *rails),
        ("timber louvre", *slats),
    )


def draw_shutters(meshes, site, repeat, a, axis, normal, bottom, columns, balconies):
    from .facade import opening_axes, placed

    pitch, rise = repeat.cell_size_m
    width = pitch * repeat.opening_width
    height = rise * repeat.opening_height
    if (
        not len(columns)
        or site.latitude is None
        or width + 0.08 > pitch / 2
        or solar_exposure(site.latitude, normal) < 0.3
    ):
        return
    _, levels = opening_axes(repeat)
    bearing = f"{np.arctan2(*normal):.3f}"
    for column in columns:
        if column in balconies:
            continue
        centre = a + axis * ((column + 0.5) * pitch)
        ends = centre + np.outer([-width, width], axis)
        if not site.clear_projection(ends, normal, 0.12):
            continue
        for row, (sill, _) in enumerate(levels):
            seed = crc32(f"{site.seed}/{column}/{row}/{bearing}".encode())
            opening = (1.0, 1.0, 1.0, 0.75, 0.5, 0.25)[seed % 6]
            for material, points, faces in shutter_parts(width, height, opening):
                placed(
                    meshes, material, points, faces, centre, axis, normal, bottom + sill
                )
