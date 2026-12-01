"""Attach hanging epiphytes to the same tessellated support as the host bark."""

import numpy as np
import shapely

from outshine.vegetation.trunk_climbers import bole_contact


def hanging_frond(rings, heights, root, bearing, radius, shape, lean):
    """Map the frond around the bark with a petiole seated on the surface."""
    x, y, fold = shape.T
    height = root - y * np.cos(lean)
    angle = bearing + (x + y * np.sin(lean)) / radius
    level = np.interp(height, heights, np.arange(len(heights)))
    points, outward = bole_contact(rings, level, angle)
    # A progressive lift with a short, free pendant tip.
    unfurl = np.clip(y / 0.042, 0, 1)
    lift = 0.012 * unfurl + 0.28 * np.maximum(y - 0.038, 0) + fold
    return points + lift[:, None] * outward


def hanging_colonies(
    rings, domain, soil_height, anchor_grade, radius, collar_height, shapes, seed
):
    """Generate separated colonies on supported, humid lower-bole surfaces."""
    rng = np.random.default_rng(seed ^ 0xF127)
    axis = rings.mean(axis=1)
    heights = np.maximum.accumulate(axis[:, 2])
    patch_count = max(4, round(2 * np.pi * radius / 0.76))
    bearings = np.linspace(0, 2 * np.pi, patch_count, endpoint=False)
    bearings += rng.uniform(0, 2 * np.pi)
    bearings += rng.uniform(-0.32, 0.32, patch_count)
    base = radius * np.column_stack((np.cos(bearings), -np.sin(bearings)))
    ground = anchor_grade(base)
    # Keep fronds above the collar zone pulled into the local terrain mesh.
    centres = np.maximum(
        ground + rng.uniform(0.63, 2.38, patch_count), collar_height + 0.40
    )
    for bearing, centre in zip(bearings, centres, strict=True):
        count = rng.integers(7, 15)
        samples = rng.uniform(-1, 1, (count, 3))
        patch_width = rng.uniform(0.07, 0.24)
        patch_height = rng.uniform(0.12, 0.27)
        variants = rng.integers(0, len(shapes), count)
        if not np.isfinite(centre):
            continue
        for (arc, z, lean), variant in zip(samples, variants, strict=True):
            location = centre + patch_height * z
            direction = bearing + patch_width * arc / radius
            shape, faces = shapes[variant]
            if not heights[0] + shape[:, 1].max() < location < heights[-1]:
                continue
            points = hanging_frond(
                rings, heights, location, direction, radius, shape, 0.36 * lean
            )
            if not shapely.intersects_xy(domain, *points[:, :2].T).all():
                continue
            floor = soil_height(points[:, :2])
            if np.all(points[:, 2] > floor + 0.10):
                yield points, faces
