"""Seat the foot of a parking ramp on a single triangulated approach surface."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles

from .drive_profile import DriveProfile
from .service_maneuver import WHEELBASE_M


@dataclass(frozen=True)
class DriveInlet:
    section: int
    seam: np.ndarray
    lift: np.ndarray


def _contact(edge, road):
    line = shapely.LineString(edge)
    xy = road[:, :, :2]
    inside = (xy.max(axis=1) >= edge.min(axis=0)) & (xy.min(axis=1) <= edge.max(axis=0))
    road = road[inside.all(axis=1)]
    polygons = shapely.polygons(road[:, :, :2])
    hits = shapely.intersects(polygons, line)
    pieces = shapely.intersection(polygons[hits], line)
    points, owners = shapely.get_coordinates(pieces, return_index=True)
    if not len(points):
        return None
    stations = shapely.line_locate_point(line, shapely.points(points))
    heights = height_on_triangles(points[:, None], road[hits][owners])[:, 0]
    order = np.argsort(stations)
    gaps = np.diff(stations[order]) > CONTACT_TOLERANCE_M
    if not np.isfinite(heights).all() or np.any(
        abs(np.diff(heights[order])[~gaps]) > CONTACT_TOLERANCE_M
    ):
        return None
    # All piece endpoints partition the seam into intervals. Reject gaps and
    # multiple road layers, even if the projected union covers the whole edge.
    intervals = shapely.length(pieces)
    if (
        abs(intervals.sum() - line.length) > CONTACT_TOLERANCE_M
        or line.length - shapely.union_all(pieces).length > CONTACT_TOLERANCE_M
    ):
        return None
    keep = order[np.r_[True, gaps]]
    if len(keep) < 2:
        return None
    return np.column_stack((points[keep], heights[keep]))


def _landing_lift(profile, i, seam, pavement):
    """Ease up to each obstruction over the preceding wheelbase."""
    xy = profile.sections[i : profile.lower_end + 1, :, :2]
    strips = shapely.polygons(np.concatenate((xy[:-1], xy[1:, ::-1]), axis=1))
    index = shapely.STRtree(strips)
    datum = seam[:, 2].max()
    high = np.full(len(strips), datum)
    for triangles in pavement:
        if not len(triangles):
            continue
        faces = shapely.polygons(triangles[:, :, :2])
        hits, panels = index.query(faces, "intersects")
        clipped = shapely.intersection(faces[hits], strips[panels])
        points, owners = shapely.get_coordinates(clipped, return_index=True)
        if len(points):
            heights = height_on_triangles(points[:, None], triangles[hits[owners]])[
                :, 0
            ]
            np.maximum.at(high, panels[owners], heights)
    run = np.r_[0, np.cumsum(np.linalg.norm(np.diff(xy.mean(axis=1), axis=0), axis=1))]
    # The first section stays on the road seam. Each subsequent panel must
    # clear the highest clipped point at both ends.
    lift = np.maximum.accumulate(high) - datum
    for panel in np.flatnonzero(np.diff(lift) > 0) + 1:
        end = run[panel]
        begin = max(0, end - WHEELBASE_M)
        first = np.searchsorted(run, begin, side="right")
        t = (run[first : panel + 1] - begin) / (end - begin)
        target = lift[panel] * t * t * (3 - 2 * t)
        lift[first - 1 : panel] = np.maximum(lift[first - 1 : panel], target)
    return lift


def seat_inlet(profile: DriveProfile, road, *, width, crossings=()):
    if not np.isfinite(width) or width <= 0:
        raise ValueError("positive finite approach width required")
    for i, section in enumerate(profile.sections[: profile.lower_end]):
        edge = section[:, :2]
        centre = edge.mean(axis=0)
        vector = edge[1] - edge[0]
        if width > np.linalg.norm(vector) + CONTACT_TOLERANCE_M:
            continue
        contact = centre + (edge - centre) * (width / np.linalg.norm(vector))
        seam = _contact(contact, road)
        if seam is not None:
            return DriveInlet(
                i, seam, _landing_lift(profile, i, seam, (road, *crossings))
            )
    return None
