"""Place a complementary one-way lane on an existing bridge deck."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

from .road_grades import carriageway_width
from .route_class import route_directions


def _road_groups(rows, direction):
    groups = defaultdict(list)
    for row in rows:
        axis, _, tags, _ = row
        source = tags.get("id")
        directions = route_directions(tags)
        if source is None or len(directions) != 1:
            continue
        forward = (np.subtract(axis.coords[-1], axis.coords[0]) @ direction) > 0
        sign = (1 if forward else -1) * directions[0]
        groups[source, tags["class"], sign].append(row)
    return groups


def _station_coverage(rows, direction):
    intervals = []
    for axis, *_ in rows:
        stations = shapely.get_coordinates(axis) @ direction
        intervals.append(shapely.LineString([(stations.min(), 0), (stations.max(), 0)]))
    return shapely.union_all(intervals)


def shared_deck_carriageways(
    footprint, direction, length, primary, secondary, reserved
):
    existing = _road_groups(primary, direction)
    candidates = _road_groups(secondary, direction)
    if not existing or not candidates:
        return ()
    primary_coverage = defaultdict(list)
    for (_, kind, sign), rows in existing.items():
        primary_coverage[kind, sign].append(_station_coverage(rows, direction))
    occupied = shapely.union_all(
        [
            reserved,
            *(
                route_area(axis, carriageway_width(tags))
                for axis, _, tags, _ in primary
            ),
        ]
    )
    accepted = []
    for key, rows in sorted(candidates.items()):
        _, kind, sign = key
        span = _station_coverage(rows, direction)
        if not any(
            span.intersection(peer).length >= 0.8 * length
            for peer in primary_coverage.get((kind, -sign), ())
        ):
            continue
        band = shapely.union_all(
            [route_area(axis, carriageway_width(tags)) for axis, _, tags, _ in rows]
        )
        tolerance = band.length * CONTACT_TOLERANCE_M
        if (
            band.difference(footprint).area > tolerance
            or band.intersection(occupied).area > tolerance
        ):
            continue
        occupied = occupied.union(band)
        accepted.extend(
            (axis, key, tags, carriageway_width(tags)) for axis, key, tags, _ in rows
        )
    return tuple(accepted)
