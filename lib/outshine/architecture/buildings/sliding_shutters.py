"""Paired sliding timber screens on exposed residential window bays."""

from functools import lru_cache
from zlib import crc32

import numpy as np

GUIDE_HEIGHT = 0.045
RAIL_HEIGHT = 0.055
SLAT_FILL = 0.8
SLAT_BACK = 0.04
SLAT_FRONT = 0.075
RAIL_BACK = 0.03
RAIL_FRONT = 0.085


def _slat_count(half):
    return max(3, round(half / 0.10))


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
        [[-width, width]],
        [[0, GUIDE_HEIGHT], [height, height + RAIL_HEIGHT]],
        -0.01,
        0.11,
    )
    low, high = GUIDE_HEIGHT + RAIL_HEIGHT, height - RAIL_HEIGHT
    rails = members(
        leaves, [[GUIDE_HEIGHT, low], [high, height]], RAIL_BACK, RAIL_FRONT
    )
    count = _slat_count(half)
    pitch = half / count
    starts = (leaves[:, :1] + np.arange(count) * pitch).ravel()
    slats = members(
        starts[:, None] + pitch * (0.5 + np.array([-0.5, 0.5]) * SLAT_FILL),
        [[low, high]],
        SLAT_BACK,
        SLAT_FRONT,
    )
    return (
        ("painted iron", *track),
        ("timber louvre", *rails),
        ("timber louvre", *slats),
    )


def shutter_plates(width, height, openings, sills, tangent):
    """Fold unresolved slat sides and cross rails into the two leaves."""
    from .facade import face_grid

    half = width / 2
    pitch = half / _slat_count(half)
    slant = abs(tangent)
    depth = SLAT_FRONT - SLAT_BACK
    fill = min(1.0, SLAT_FILL + depth * slant / pitch)
    leaf_height = height - GUIDE_HEIGHT
    covered = leaf_height - (1 - fill) * (leaf_height - 2 * RAIL_HEIGHT)
    inner = half * openings
    outer = inner + half * covered / leaf_height
    left = np.column_stack((-outer, -inner, -inner, -outer))
    right = np.column_stack((inner, outer, outer, inner))
    x = np.vstack((left, right))
    y = np.tile(sills, 2)[:, None] + [GUIDE_HEIGHT, GUIDE_HEIGHT, height, height]
    # Once the gaps close in projection, the outside edge adds visible depth.
    side = max(0, depth - (1 - SLAT_FILL) * pitch / max(slant, 1e-8))
    rail_fraction = 2 * RAIL_HEIGHT / leaf_height
    tilt = side + rail_fraction * (RAIL_FRONT - RAIL_BACK - side)
    z = (SLAT_FRONT + SLAT_BACK) / 2 + np.sign(tangent) * tilt * np.array(
        [0.5, -0.5, -0.5, 0.5]
    )
    return np.column_stack((x.ravel(), y.ravel(), np.tile(z, len(x)))), face_grid(
        len(x)
    )


def draw_shutters(
    meshes, site, repeat, a, axis, normal, bottom, columns, balconies, view
):
    from .facade import OPENING_PIXELS, opening_axes, placed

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
    eye = np.asarray(view.eye) - a
    across = eye @ normal
    vertical = bottom + levels.mean(axis=1) - view.elevation
    slat_pitch = width / (2 * _slat_count(width / 2))
    bearing = f"{np.arctan2(*normal):.3f}"
    for column in columns:
        if column in balconies:
            continue
        station = (column + 0.5) * pitch
        along = eye @ axis - station
        # Measure pitch perpendicular to the projected vertical slats.
        # Looking up shortens the slats, but preserves their horizontal spacing.
        horizontal = np.hypot(across, along)
        if not horizontal:
            continue
        distance = np.maximum(1, np.hypot(horizontal, vertical))
        pixels = view.focal * abs(across) / (horizontal * distance)
        rows = np.flatnonzero(pixels * width / 2 >= OPENING_PIXELS)
        if not len(rows):
            continue
        centre = a + axis * station
        ends = centre + np.outer([-width, width], axis)
        if not site.clear_projection(ends, normal, 0.12):
            continue
        flat = pixels[rows] * slat_pitch < 2
        openings = np.array(
            [
                (1.0, 1.0, 1.0, 0.75, 0.5, 0.25)[
                    crc32(f"{site.seed}/{column}/{row}/{bearing}".encode()) % 6
                ]
                for row in rows
            ]
        )
        if flat.any():
            plates = shutter_plates(
                width, height, openings[flat], levels[rows[flat], 0], along / across
            )
            placed(meshes, "timber louvre", *plates, centre, axis, normal, bottom)
        for row, opening in zip(rows[~flat], openings[~flat], strict=True):
            for material, points, faces in shutter_parts(width, height, opening):
                placed(
                    meshes,
                    material,
                    points,
                    faces,
                    centre,
                    axis,
                    normal,
                    bottom + levels[row, 0],
                )
