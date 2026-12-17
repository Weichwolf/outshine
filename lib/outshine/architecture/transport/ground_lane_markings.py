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
    PAINT_WIDTH_M,
    TWO_WAY_MARKED_CLASSES,
    allows_lane_markings,
    lane_divider_paint,
)
from .ramp_contacts import RampExit, connect_ramp_courses
from .route_class import route_class
from .route_graph import ROADS, _attributes
from .service_maneuver import HALF_TRACK_M
from .turning_wear import turning_tracks


def _lane_count(tags, width, traffic):
    kind = route_class(tags)
    if (
        not allows_lane_markings(tags)
        or tags.get("junction") == "roundabout"
        or kind in {"track", "raceway"}
    ):
        return 0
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
    directions: tuple[int, ...] = (1, -1)
    exit_contact: RampExit | None = None


def _junctions(axes, widths, bounds):
    """Return crossing centres and the distance over which traffic fans out."""
    window = shapely.box(*bounds).buffer(widths.max(initial=0))
    index = shapely.STRtree(axes)
    nearby = index.query(window)
    a, b = index.query(axes[nearby], "intersects")
    a = nearby[a]
    pairs = np.column_stack((a, b))[a < b]
    intersections = shapely.intersection(axes[pairs[:, 0]], axes[pairs[:, 1]])
    points, owners = shapely.get_parts(intersections, return_index=True)
    keep = (
        shapely.get_type_id(points) == shapely.GeometryType.POINT
    ) & shapely.intersects(points, window)
    points, pairs = points[keep], pairs[owners[keep]]
    lines = axes[pairs]
    along = shapely.line_locate_point(lines, points[:, None])
    start = shapely.line_interpolate_point(lines, np.maximum(0, along - 1))
    end = shapely.line_interpolate_point(lines, along + 1)
    dx = shapely.get_x(end) - shapely.get_x(start)
    dy = shapely.get_y(end) - shapely.get_y(start)
    length = np.hypot(dx, dy)
    cross = np.abs(dx[:, 0] * dy[:, 1] - dx[:, 1] * dy[:, 0])
    sine = cross / np.maximum(length[:, 0] * length[:, 1], 1e-12)
    radii = widths[pairs].max(axis=1) * sine
    keep = radii > 0
    # A side road ending on a through road transfers wear to the turning arcs.
    ends = np.minimum(along, shapely.length(lines) - along) <= CONTACT_TOLERANCE_M
    terminating = np.where(ends & ~ends[:, ::-1], along, np.nan)
    return shapely.STRtree(points[keep]), radii[keep], pairs[keep], terminating[keep]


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
        self.axes = np.array([course.axis for course in courses], dtype=object)
        self.widths = np.array([course.width for course in courses])
        self.lanes = np.array([course.lanes for course in courses])
        self.index = shapely.STRtree([course.footprint for course in courses])
        self.junctions, self.radii, self.pairs, self.terminating = _junctions(
            self.axes, self.widths, bounds
        )

        self.tracks = shapely.STRtree(
            list(turning_tracks(courses, self.junctions.geometries, self.pairs))
        )

    def sample(self, vertices):
        xy = vertices[:, :2]
        wear = self._pressure(xy)
        ids = np.flatnonzero(wear)
        dz = vertices[ids, 2] - self.height(xy[ids])
        wear[ids[~np.isfinite(dz) | (np.abs(dz) > CONTACT_TOLERANCE_M)]] = 0
        return wear

    def worn_markings(self, markings, adhesion, *, focal):
        """Chip the perimeter of ground paint where tyre paths cross weak binder."""
        if not markings:
            return markings
        radius = PAINT_WIDTH_M / 4
        distance = shapely.distance(markings, shapely.Point(self.eye))
        # Keep chips finer than half a pixel out of the triangle overlay.
        tolerance = np.maximum(0.002, 0.5 * distance / focal)
        nearby = np.flatnonzero((distance < self.reach) & (tolerance < radius))
        if not len(nearby):
            return markings
        paint = np.asarray(markings, dtype=object).copy()
        edges = shapely.segmentize(shapely.boundary(paint[nearby]), radius)
        xy, owner = shapely.get_coordinates(edges, return_index=True)
        depth = radius * self._pressure(xy) * np.clip(1.5 - 2 * adhesion(xy), 0, 1)
        active = depth > tolerance[nearby[owner]]
        if not active.any():
            return markings
        # A diamond suffices when the chord error is below the same tolerance.
        shallow = depth * (1 - np.sqrt(0.5)) <= tolerance[nearby[owner]]
        chips = np.empty(len(depth), dtype=object)
        for mask, segments in ((active & shallow, 1), (active & ~shallow, 2)):
            chips[mask] = shapely.buffer(
                shapely.points(xy[mask]), depth[mask], quad_segs=segments
            )
        rows, starts = np.unique(owner[active], return_index=True)
        for row, pieces in zip(nearby[rows], np.split(chips[active], starts[1:])):
            paint[row] = paint[row].difference(shapely.union_all(pieces))
        return tuple(paint)

    def _pressure(self, xy):
        distance = np.linalg.norm(xy - self.eye, axis=1)
        indices = np.flatnonzero(distance < self.reach)
        wear = np.zeros(len(xy), dtype="f4")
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
        gauge = np.minimum(HALF_TRACK_M, 0.27 * lane)
        spread = np.zeros(len(hit))
        through = np.ones(len(hit))
        if len(self.radii):
            p, j = self.junctions.query(points[hit], "dwithin", self.radii.max())
            related = (self.pairs[j] == row[p, None]).any(axis=1)
            p, j = p[related], j[related]
            d = shapely.distance(points[hit[p]], self.junctions.geometries[j])
            t = np.maximum(0, 1 - d / self.radii[j])
            np.maximum.at(spread, p, t * t * (3 - 2 * t))
            arm = (self.pairs[j, 1] == row[p]).astype(int)
            end = self.terminating[j, arm]
            terminal = np.isfinite(end)
            k = p[terminal]
            if len(k):
                station = shapely.line_locate_point(self.axes[row[k]], points[hit[k]])
                remaining = np.abs(station - end[terminal])
                fade = np.clip(remaining / half[k], 0, 1)
                np.minimum.at(through, k, fade * fade * (3 - 2 * fade))
        sigma = 0.26 + 0.48 * spread
        pressure = (0.26 / sigma) * np.exp(-0.5 * ((lateral - gauge) / sigma) ** 2)
        pressure *= np.clip((half - offset) / 0.45, 0, 1)
        np.maximum.at(wear, indices[hit], pressure * through)
        if len(self.tracks):
            # Fade tyre pressure at each tangent instead of stamping a round
            # end cap in the intersection. Overlapping turns share the finish.
            candidates = np.unique(hit)
            p, row = self.tracks.query(points[candidates], "dwithin", 1.2)
            p = candidates[p]
            tracks = self.tracks.geometries[row]
            across = shapely.distance(points[p], tracks)
            along = shapely.line_locate_point(tracks, points[p])
            fade = np.minimum(
                1, np.minimum(along, shapely.length(tracks) - along) / 1.3
            )
            pressure = 0.62 * np.exp(-0.5 * (across / 0.38) ** 2)
            np.maximum.at(wear, indices[p], pressure * fade)
        wear *= np.clip((self.reach - distance) / (self.reach - self.full_detail), 0, 1)
        return wear


def ground_lane_markings(
    routes, pavement, reserved, widths, replacements, *, traffic=None, crosswalks=None
):
    if pavement.is_empty:
        return ()
    domain = pavement.difference(reserved)
    window = shapely.box(*pavement.bounds)
    retained = ground_route_parts(carried_routes=replacements)
    courses, footprints, owners = [], [], []
    local_traffic, domains, ramps = [], [], []
    for geometry, tags in routes:
        width = at_grade_width(tags)
        if width is None or route_class(tags) not in ROADS:
            continue
        access = _attributes(tags)
        for part in shapely.get_parts(geometry):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            axis = shapely.normalize(part)
            actual = widths.get(axis, width)
            if not axis.dwithin(window, actual / 2):
                continue
            owner = ground_route_source(axis, tags)
            count = _lane_count(tags, actual, access)
            for course in retained(axis, tags, carriageway=True):
                envelope = route_area(course, actual).intersection(window)
                if envelope.is_empty:
                    continue
                if traffic is not None and access.public_modes.intersection(
                    {"motor", "bus"}
                ):
                    lanes = mapped_lane_count(tags) or (
                        2 if actual >= 2 * MINIMUM_LANE_WIDTH_M else 1
                    )
                    lanes = min(lanes, max(1, int(actual / MINIMUM_LANE_WIDTH_M)))
                    directions = access.directions
                    if axis.coords[0] != part.coords[0]:
                        directions = tuple(-sign for sign in directions)
                    if tags.get("ramp") in (1, "1", "yes", "true") and course.equals(
                        axis
                    ):
                        ramps.append(len(local_traffic))
                    domains.append(access.domain)
                    local_traffic.append(
                        TrafficCourse(course, envelope, actual, lanes, directions)
                    )
                footprints.append(envelope)
                owners.append(owner)
                if count:
                    courses.append((axis, actual, count, owner, envelope))
    if traffic is not None:
        connect_ramp_courses(local_traffic, domains, ramps, pavement)
        traffic.extend(local_traffic)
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
    # Drop the whole dash at a crossing. Clipping it leaves spurs on the bars.
    if crosswalks is not None and not crosswalks.is_empty:
        shapely.prepare(crosswalks)
        paint = np.asarray(paint, dtype=object)
        paint = paint[shapely.disjoint(crosswalks, paint)]
    return tuple(part for part in paint if part.geom_type == "Polygon")
