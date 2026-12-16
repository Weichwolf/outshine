from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    at_grade_width,
    ground_route_parts,
    ground_route_source,
    indexed_surface_elevations,
    mapped_lane_count,
    route_area,
)

from .bridge_lane_layout import (
    MINIMUM_LANE_WIDTH_M,
    TWO_WAY_MARKED_CLASSES,
    allows_lane_markings,
    lane_divider_paint,
)
from .route_class import route_class
from .route_graph import ROADS, _attributes


def _lane_count(tags, width):
    kind = route_class(tags)
    if (
        not allows_lane_markings(tags)
        or tags.get("junction") == "roundabout"
        or kind in {"track", "raceway"}
    ):
        return 0
    traffic = _attributes(tags)
    if not traffic.public_modes.intersection({"motor", "bus"}):
        return 0
    count = mapped_lane_count(tags)
    if not count and len(traffic.directions) == 2 and kind in TWO_WAY_MARKED_CLASSES:
        count = 2
    return count if count >= 2 and width / count >= MINIMUM_LANE_WIDTH_M else 0


@dataclass(frozen=True, slots=True)
class TrafficCourse:
    axis: shapely.LineString
    footprint: shapely.Geometry
    width: float
    lanes: int


class WheelPolish:
    """Repeated wheel traffic on the fitted ground deck only."""

    reach = 30.0
    full_detail = 16.0

    def __init__(self, courses, ground, eye):
        self.eye = np.asarray(eye[:2])
        bounds = (*self.eye - self.reach, *self.eye + self.reach)
        vertices, faces = ground
        window = scan_window_faces(vertices, faces, bounds)
        self.height = indexed_surface_elevations((vertices, faces[window]))
        self.axes = np.array([course.axis for course in courses])
        self.widths = np.array([course.width for course in courses])
        self.lanes = np.array([course.lanes for course in courses])
        self.index = shapely.STRtree([course.footprint for course in courses])

    def sample(self, vertices):
        xy = vertices[:, :2]
        distance = np.linalg.norm(xy - self.eye, axis=1)
        indices = np.flatnonzero(distance < self.reach)
        wear = np.zeros(len(vertices), dtype="f4")
        if not len(indices):
            return wear
        points = shapely.points(xy[indices])
        hit, row = self.index.query(points, "intersects")
        if not len(hit):
            return wear
        offset = shapely.distance(points[hit], self.axes[row])
        half = self.widths[row] / 2
        lane = self.widths[row] / self.lanes[row]
        lateral = np.abs((offset + half) % lane - lane / 2)
        gauge = np.minimum(0.78, 0.27 * lane)
        pressure = np.exp(-0.5 * ((lateral - gauge) / 0.26) ** 2)
        pressure *= np.clip((half - offset) / 0.45, 0, 1)
        np.maximum.at(wear, indices[hit], pressure)
        ids = np.flatnonzero(wear)
        dz = vertices[ids, 2] - self.height(xy[ids])
        wear[ids[np.abs(dz) > CONTACT_TOLERANCE_M]] = 0
        wear *= np.clip((self.reach - distance) / (self.reach - self.full_detail), 0, 1)
        return wear


def ground_lane_markings(
    routes, pavement, reserved, widths, replacements, *, traffic=None
):
    if pavement.is_empty:
        return ()
    domain = pavement.difference(reserved)
    window = shapely.box(*pavement.bounds)
    retained = ground_route_parts(carried_routes=replacements)
    courses, footprints, owners = [], [], []
    for geometry, tags in routes:
        width = at_grade_width(tags)
        if width is None or route_class(tags) not in ROADS:
            continue
        for part in shapely.get_parts(geometry):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            axis = shapely.normalize(part)
            actual = widths.get(axis, width)
            if not axis.dwithin(window, actual / 2):
                continue
            owner = ground_route_source(axis, tags)
            count = _lane_count(tags, actual)
            for course in retained(axis, tags, carriageway=True):
                envelope = route_area(course, actual).intersection(window)
                if envelope.is_empty:
                    continue
                if traffic is not None and _attributes(tags).public_modes.intersection(
                    {"motor", "bus"}
                ):
                    lanes = mapped_lane_count(tags) or (
                        2 if actual >= 2 * MINIMUM_LANE_WIDTH_M else 1
                    )
                    lanes = min(lanes, max(1, int(actual / MINIMUM_LANE_WIDTH_M)))
                    traffic.append(TrafficCourse(course, envelope, actual, lanes))
                footprints.append(envelope)
                owners.append(owner)
                if count:
                    courses.append((axis, actual, count, owner, envelope))
    if not courses or domain.is_empty:
        return ()
    index = shapely.STRtree(footprints)
    paint = []
    for axis, width, count, owner, envelope in courses:
        intersections = [
            index.geometries[i]
            for i in index.query(envelope, "intersects")
            if owners[i] != owner
        ]
        available = envelope.intersection(domain).difference(
            shapely.union_all(intersections)
        )
        if available.is_empty:
            continue
        course_paint = lane_divider_paint(axis, width, count, window=available)
        if course_paint:
            paint.extend(
                shapely.get_parts(
                    shapely.union_all(course_paint).intersection(available)
                )
            )
    return tuple(part for part in paint if part.geom_type == "Polygon")
