"""Shared longitudinal terrain prior for surface tracks beside platforms."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.platform_surfaces import PROFILE_SPACING_M
from outshine.architecture.transport.rail_deck_alignment import (
    approach_rise,
    terminal_modes_for,
)
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE
from outshine.geometry.polygons import polygons

from .rail_station import MINIMUM_LINTEL, PLATFORM_REACH_M


def station_grade(height, platforms, extent, *, survey=None):
    if platforms.is_empty:
        return height
    # Include the neighbouring track behind each platform track.
    corridor = 2 * PLATFORM_REACH_M + BALLAST_WIDTH
    plans = []
    source = platforms if survey is not None else platforms.intersection(extent)
    for group in polygons(source.buffer(corridor)):
        if not group.intersects(extent):
            continue
        outline = group if survey is not None else group.intersection(extent)
        edges = np.diff(
            shapely.get_coordinates(outline.minimum_rotated_rectangle), axis=0
        )
        lengths = np.linalg.norm(edges, axis=1)
        along = edges[lengths.argmax()] / lengths.max()
        origin = np.asarray(outline.centroid.coords[0])
        samples = shapely.get_coordinates(
            outline.convex_hull.segmentize(PROFILE_SPACING_M)
        )[:-1]
        z = height(samples) if survey is None else survey(samples)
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


def fit_deck_clearance(halls, decks, volumes, courses):
    """Raise the shed over a confirmed bridge entry before clipping the final deck."""
    entries = {}
    for hall in halls.values():
        for point, axis in hall.bridge_entries:
            entries.setdefault(point, []).append(axis)
    if not entries:
        return volumes
    modes = terminal_modes_for(courses)
    levels = {}
    for deck in decks:
        for course in deck.courses:
            for point in (course.coords[0], course.coords[-1]):
                if point in entries and deck.mode in modes.get(point, ()):
                    levels[point] = max(
                        levels.get(point, -np.inf), float(deck.height(point))
                    )
    if not levels:
        return volumes
    outlines = list(halls)
    tracks = shapely.STRtree([halls[o].ballast for o in outlines])
    required = {}
    for point, level in levels.items():
        for axis in entries[point]:
            # A span downstream of a deck needs the approach height at the roof.
            grade = level - approach_rise(axis.distance(shapely.Point(point)))
            for i in tracks.query(axis, "intersects"):
                outline = outlines[i]
                required[outline] = max(grade, required.get(outline, -np.inf))
    revised = {}
    for outline, level in required.items():
        hall = halls[outline]
        ceiling = (
            level + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + LOWER_CLEARANCE["rail"] + 0.15
        )
        if ceiling > hall.ceiling:
            revised[outline] = replace(
                hall, ceiling=ceiling, ceiling_limit=max(hall.ceiling_limit, ceiling)
            )
    if not revised:
        return volumes
    result = []
    for volume in volumes:
        hall = revised.get(volume.footprint)
        if hall is not None and volume.bottom == halls[volume.footprint].ceiling:
            volume = replace(
                volume,
                bottom=hall.ceiling,
                top=max(volume.top, hall.ceiling + MINIMUM_LINTEL),
            )
        result.append(volume)
    halls.update(revised)
    return result
