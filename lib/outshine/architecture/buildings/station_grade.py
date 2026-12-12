"""Shared longitudinal terrain prior for surface tracks beside platforms."""

import numpy as np
import shapely

from outshine.architecture.transport.platform_surfaces import PROFILE_SPACING_M
from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
)
from outshine.geometry.polygons import polygons

from .rail_station import PLATFORM_REACH_M


def station_grade(height, platforms, extent):
    if platforms.is_empty:
        return height
    # Include the neighbouring track behind each platform track.
    corridor = 2 * PLATFORM_REACH_M + BALLAST_WIDTH
    plans = []
    for group in polygons(platforms.intersection(extent).buffer(corridor)):
        outline = group.intersection(extent)
        edges = np.diff(
            shapely.get_coordinates(outline.minimum_rotated_rectangle), axis=0
        )
        lengths = np.linalg.norm(edges, axis=1)
        along = edges[lengths.argmax()] / lengths.max()
        origin = np.asarray(outline.centroid.coords[0])
        samples = shapely.get_coordinates(
            outline.convex_hull.segmentize(PROFILE_SPACING_M)
        )[:-1]
        z = height(samples)
        if not np.isfinite(z).all():
            continue
        slope, level = np.polyfit((samples - origin) @ along, z, 1)
        grade = np.clip(slope, -MAXIMUM_RAIL_GRADE, MAXIMUM_RAIL_GRADE)
        gradient = along * grade
        correction = level + (samples - origin) @ gradient - z
        run = max(corridor, np.max(abs(correction)) / MAXIMUM_RAIL_GRADE)
        plans.append((group, origin, gradient, level, run))

    if not plans:
        return height

    def prior(xy):
        terrain = height(xy)
        points = shapely.points(xy)
        change = np.zeros(len(xy))
        weights = np.zeros(len(xy))
        for group, origin, gradient, level, run in plans:
            delta = level + (xy - origin) @ gradient - terrain
            distance = shapely.distance(points, group)
            # Fade each cut or fill over the run needed to regain the terrain.
            weight = np.maximum(0, 1 - distance / run)
            weights += weight
            change += delta * weight
        return terrain + change / np.maximum(1, weights)

    return prior
