"""Tangent kerb returns inside enclosed gaps between ground carriageways."""

import numpy as np
import shapely

from outshine.geometry.polygons import FootprintIndex
from outshine.terrain.ground_surface import ROAD_WIDTH


def _rounded_ring(ring, obstacles):
    island = shapely.Polygon(ring)
    points = shapely.get_coordinates(ring)[:-1]
    if not ring.is_ccw:
        points = points[::-1]
    arcs = {}
    edges = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(edges, axis=1)
    direction = edges / np.maximum(lengths[:, None], 1e-9)
    incoming = np.roll(direction, 1, axis=0)
    sine = incoming[:, 0] * direction[:, 1] - incoming[:, 1] * direction[:, 0]
    turns = np.arctan2(sine, (incoming * direction).sum(axis=1))
    for i in np.flatnonzero((turns > np.pi / 3) & (sine > 1e-6)):
        # Keep a straight between adjacent returns, even on short islands.
        ratio = np.tan(turns[i] / 2)
        radius = min(
            ROAD_WIDTH["minor"] / 4, 0.4 * min(lengths[i - 1], lengths[i]) / ratio
        )
        if radius * (1 / np.cos(turns[i] / 2) - 1) < 0.04:
            continue
        tip = points[i]
        start = tip - incoming[i] * (radius * ratio)
        end = tip + direction[i] * (radius * ratio)
        normal = np.array([-incoming[i, 1], incoming[i, 0]])
        steps = int(np.ceil(turns[i] / (np.pi / 16)))
        angle = np.linspace(0, turns[i], steps + 1)[1:-1, None]
        arc = start + radius * (
            np.sin(angle) * incoming[i] + (1 - np.cos(angle)) * normal
        )
        patch = shapely.Polygon([tip, start, *arc, end])
        if not patch.is_valid:
            continue
        if len(obstacles.index.query(patch, predicate="intersects")):
            continue
        if patch.difference(island).area <= 1e-9:
            arcs[i] = np.vstack((start, arc, end))
    if not arcs:
        return ring
    fitted = shapely.LinearRing(
        np.vstack([arcs.get(i, p) for i, p in enumerate(points)])
    )
    if not fitted.is_valid:
        return ring
    return fitted if ring.is_ccw else fitted.reverse()


def round_road_islands(road, reserved):
    if road.geom_type not in ("Polygon", "MultiPolygon"):
        return road
    parts = shapely.get_parts(road)
    if not np.any(shapely.get_num_interior_rings(parts)):
        return road
    obstacles = FootprintIndex(reserved)
    fitted = []
    for area in parts:
        holes = [_rounded_ring(ring, obstacles) for ring in area.interiors]
        fitted.append(shapely.Polygon(area.exterior, holes) if holes else area)
    result = fitted[0] if len(fitted) == 1 else shapely.MultiPolygon(fitted)
    return result if result.is_valid else road
