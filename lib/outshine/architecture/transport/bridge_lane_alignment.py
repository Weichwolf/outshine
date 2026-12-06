"""Separate adjacent inferred lanes while retaining the mapped bridge ends."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area

from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions

LATERAL_MARGIN_M = 0.10
ALIGNMENT_STEP_M = 3.0
CONTACT_TOLERANCE_M = 2e-6


@dataclass(frozen=True, slots=True)
class BridgeLaneAlignment:
    axis: shapely.LineString
    lower_axis: shapely.LineString
    lower_width: float


def _inferred_oneway(tags):
    return (
        tags.get("class") in GRADE_LIMITS
        and tags.get("oneway") in (1, -1, "yes", "1", "-1")
        and len(route_directions(tags)) == 1
        and not any(
            key == "width"
            or key.startswith(("width:", "lanes:"))
            or key in {"lanes", "maxwidth"}
            for key in tags
        )
    )


def _parallel_at_contact(axis, lower):
    nearest = shapely.get_parts(shapely.boundary(shapely.shortest_line(axis, lower)))
    directions = []
    for line, point in zip((axis, lower), nearest, strict=True):
        at = shapely.line_locate_point(line, point)
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(
                line, np.clip(at + np.array([-2, 2]), 0, line.length)
            )
        )
        directions.append(xy[1] - xy[0])
    forward, beside = directions
    return (forward @ beside) ** 2 >= 0.75 * (forward @ forward) * (beside @ beside)


def _separate(axis, width, lower, lower_width, zone):
    length = axis.length
    positions = shapely.points(shapely.get_coordinates(zone))
    stations = shapely.line_locate_point(axis, positions)
    start, stop = stations.min(), stations.max()
    reverse = start < length - stop
    if reverse:
        axis = axis.reverse()
        start, stop = length - stop, length - start
    if length - stop > width or stop - start > 16 * width:
        return None
    separation = (width + lower_width) / 2 - axis.distance(lower) + LATERAL_MARGIN_M
    if separation > width / 4:
        return None
    lead, tail = 10 * width, 4 * width
    xy = shapely.get_coordinates(axis)
    vertices = np.r_[0.0, np.linalg.norm(np.diff(xy, axis=0), axis=1).cumsum()]
    samples = np.arange(max(0.0, start - lead - 2 * width), length, ALIGNMENT_STEP_M)
    at = np.unique(np.r_[vertices, samples, length])
    tangents = np.clip(at[:, None] + [-2, 0, 2], 0, length)
    points = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, tangents.ravel())
    ).reshape(-1, 3, 2)
    forward = points[:, 2] - points[:, 0]
    norm = np.linalg.norm(forward, axis=1)
    if (norm <= CONTACT_TOLERANCE_M).any():
        return None
    normal = forward[:, ::-1] * [-1, 1] / norm[:, None]
    weight = np.minimum(
        np.clip((at - start + lead) / lead, 0, 1), np.clip((length - at) / tail, 0, 1)
    )
    delta = (separation * weight**2 * (3 - 2 * weight))[:, None] * normal
    other = route_area(lower, lower_width)
    for direction in (1, -1):
        shifted = shapely.LineString(points[:, 1] + direction * delta)
        pavement = route_area(shifted, width)
        if (
            shifted.is_simple
            and pavement.intersection(other).area <= 1e-8
            and pavement.buffer(CONTACT_TOLERANCE_M).covers(axis)
        ):
            return shifted.reverse() if reverse else shifted
    return None


def separate_bridge_lane(axis, tags, neighbors):
    if not _inferred_oneway(tags):
        return None
    width = carriageway_width(tags)
    pavement = route_area(axis, width)
    candidates = {}
    for lower, props in neighbors:
        if (
            lower.geom_type != "LineString"
            or props.get("brunnel")
            or not _inferred_oneway(props)
            or at_grade_width(props) is None
            or axis.intersects(lower)
        ):
            continue
        inferred = carriageway_width(props)
        adjusted = min(width, inferred)
        if adjusted < 3.0:
            continue
        overlap = pavement.intersection(route_area(lower, adjusted))
        if overlap.area > 1e-8 and _parallel_at_contact(axis, lower):
            candidates[shapely.normalize(lower)] = lower, adjusted, overlap
    if len(candidates) != 1:
        return None
    ((lower, adjusted, overlap),) = candidates.values()
    shifted = _separate(axis, width, lower, adjusted, overlap)
    return (
        BridgeLaneAlignment(shifted, lower, adjusted) if shifted is not None else None
    )
