"""Seat the foot of a parking ramp on a single triangulated approach surface."""

from dataclasses import dataclass

import numpy as np
import shapely
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles

from .drive_profile import DriveProfile


@dataclass(frozen=True)
class DriveInlet:
    section: int
    seam: np.ndarray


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


def seat_inlet(profile: DriveProfile, road, *, width):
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
            return DriveInlet(i, seam)
    return None
