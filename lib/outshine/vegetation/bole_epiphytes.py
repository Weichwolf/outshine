"""Attach hanging epiphytes to the same tessellated support as the host bark."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.triangle_contacts import TriangleContacts
from outshine.vegetation.trunk_climbers import bole_contact


@dataclass(frozen=True, slots=True)
class BoleRosette:
    anchor: np.ndarray
    outward: np.ndarray
    parts: dict


def bole_rosettes(stem, domain, soil_height, templates, seed):
    """Seat free-hanging fronds in bark and reserve their grown footprint."""
    rings = stem["rings"]
    heights = np.maximum.accumulate(rings[:, :, 2].mean(axis=1))
    triangles = stem["vertices"][stem["faces"]]
    rng = np.random.default_rng(seed ^ 0xAA93)
    count = int(rng.integers(1, 3))
    position = heights[0] + rng.uniform(1.04, 3.05, count)
    valid = position < heights[-1]
    levels = np.interp(position[valid], heights, np.arange(len(heights)))
    bearings = rng.uniform(-np.pi, np.pi, count)[valid]
    anchors, normals = bole_contact(rings, levels, bearings)
    variants = rng.integers(0, len(templates), count)[valid]
    for anchor, normal, variant in zip(anchors, normals, variants, strict=True):
        up = np.array([0.0, 0.0, 1.0])
        lateral = np.cross(normal, up)
        frame = np.stack((lateral, normal, up))
        parts = {
            name: (anchor - normal * 0.002 + vertices @ frame, faces)
            for name, (vertices, faces) in templates[variant].items()
        }
        points = np.concatenate([vertices for vertices, _ in parts.values()])
        if not shapely.covers(domain, shapely.MultiPoint(points[:, :2]).convex_hull):
            continue
        if np.any(points[:, 2] < soil_height(points[:, :2]) + 0.015):
            continue
        lower, upper = points.min(axis=0), points.max(axis=0)
        tangent = triangles @ lateral
        along = points @ lateral
        local = (triangles[:, :, 2].max(axis=1) >= lower[2]) & (
            triangles[:, :, 2].min(axis=1) <= upper[2]
        )
        local &= (tangent.max(axis=1) >= along.min()) & (tangent.min(axis=1) <= along.max())
        if not local.any():
            continue
        bark = TriangleContacts(triangles[local])
        span = np.ptp(triangles[local] @ normal) + 0.08
        rows, _, contact, _ = bark.first_hits(points + span * normal, -normal, reach=1.8 * span)
        # The petiole base enters the bark, while the free ribbon clears it.
        if ((contact - points[rows]) @ normal > 0.005).any():
            continue
        yield BoleRosette(anchor, normal, parts)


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
