"""Fit a contour-following walk to a turning space on an existing path."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import at_grade_width

from .passage_pavement import MAXIMUM_GRADE
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .road_grade_contacts import pavement_edge_profile, profile_grade, surface_index
from .route_class import route_class
from .route_graph import _attributes
from .walk_approach_grades import PASSAGE_WIDTH_M


@dataclass(frozen=True, slots=True)
class TurningSpace:
    floor: shapely.Polygon
    rim: shapely.Geometry
    level: float


def departure_apron(course, islands, available, width):
    """Rebuild an isolated landing in the crossing frame, up to its full width."""
    start, bend = np.asarray(course.coords[:2])
    axis = bend - start
    axis /= np.linalg.norm(axis)
    half = width / 2 * axis[::-1] * [-1, 1]
    origin = shapely.Point(start)
    # Adjacent paving triangles can differ by a rounding step at their diagonal.
    nearby = islands[shapely.dwithin(islands, origin, width)]
    tol = CONTACT_TOLERANCE_M
    for part in shapely.get_parts(shapely.union_all(nearby, grid_size=1e-6)):
        if not part.covers(origin):
            continue
        offsets = shapely.get_coordinates(part) - start
        if np.any(np.linalg.norm(offsets, axis=1) > width):
            continue
        # Keep knots from the retained pavement profile. Tiny lateral spurs in
        # the triangulated outline must not change the solver's transverse edge.
        depth = round(np.max(offsets @ axis) / tol) * tol
        if depth <= tol:
            continue
        lip = np.stack((start - half, start + half))
        apron = shapely.Polygon(np.vstack((lip, lip[::-1] + depth * axis)))
        if (
            part.buffer(2 * tol).covers(apron)
            and apron.difference(available).buffer(-tol).is_empty
        ):
            return apron, shapely.LineString(lip)
    return None


def landing_seams(port, approach, span, walk, width, spacing):
    """Keep the road intact and move an unsuitable seam inside its paved landing."""
    axis = approach - port
    axis /= np.linalg.norm(axis)
    half = axis[::-1] * [-1, 1] * (width / 2)
    index = surface_index(walk)

    def usable(point):
        edge = shapely.LineString([point - half, point + half])
        profile = pavement_edge_profile(walk, index, edge)
        return (
            profile is not None and profile_grade(profile) <= CROSSING_CROSSFALL + 1e-7
        )

    if usable(port):
        return ()
    room = min(
        PASSAGE_WIDTH_M, span.distance(shapely.Point(port)) - CONTACT_TOLERANCE_M
    )
    offsets = np.arange(room, 0, -spacing / 2)
    return tuple(point for point in port - offsets[:, None] * axis if usable(point))


def walk_axes(routes, window):
    return shapely.STRtree(
        [
            axis
            for lines, tags in routes
            if route_class(tags) == "path"
            and (width := at_grade_width(tags)) is not None
            and width >= 2 * PASSAGE_WIDTH_M
            and window.intersects(lines)
            and "walk" in _attributes(tuple(tags.items())).public_modes
            for axis in shapely.get_parts(lines)
            if axis.geom_type == "LineString" and not axis.is_empty
        ]
    )


def turning_floor(axes, tail, support):
    """Reserve a turn and a transition back to the path on either side."""
    point = shapely.Point(tail)
    index = axes.nearest(point)
    if index is None:
        return None
    line = axes.geometries[index]
    run = 2 * PASSAGE_WIDTH_M
    at = line.project(point)
    if min(at, line.length - at) < run:
        return None
    start, centre, end = shapely.get_coordinates(
        shapely.line_interpolate_point(line, at + np.array([-run, 0, run]))
    )
    chord = shapely.LineString([start, end])
    if chord.length < 2 * run - CONTACT_TOLERANCE_M:
        return None
    apron = chord.buffer(PASSAGE_WIDTH_M, cap_style="flat")
    if not apron.covers(point) or not support.covers(apron):
        return None
    floor = shapely.LineString([(centre + start) / 2, (centre + end) / 2])
    return centre, floor.buffer(PASSAGE_WIDTH_M, cap_style="flat"), apron


def hillside_course(source, approach, centre, ground, available, trials):
    """Rank single bends by mean earthwork plus the grade cost of extra run."""
    chord = centre - approach
    span = np.linalg.norm(chord)
    if span <= 2 * PASSAGE_WIDTH_M:
        return None
    normal = chord[::-1] * [-1, 1] / span
    count = min(trials, int(span / PASSAGE_WIDTH_M))
    offsets = np.arange(-count, count + 1) * (PASSAGE_WIDTH_M / 2)
    start, end = ground(np.stack((source, centre)))
    if not (np.isfinite(start) and np.isfinite(end)):
        return None
    lead = np.linalg.norm(approach - source)
    runs = np.hypot(span, 2 * offsets)
    climbs = lead + runs - PASSAGE_WIDTH_M
    feasible = climbs * MAXIMUM_GRADE >= abs(end - start) - 2 * CONTACT_TOLERANCE_M
    if not feasible.any():
        return None
    shifts = normal * offsets[feasible, None]
    fractions = np.linspace(0, 1, 1 + int(np.ceil(span / PASSAGE_WIDTH_M)))
    along = approach + fractions[:, None] * chord
    weight = 2 * np.minimum(fractions, 1 - fractions)
    points = along + weight[:, None] * shifts[:, None]
    heights = ground(points.reshape(-1, 2)).reshape(points.shape[:2])
    reach = lead + runs[feasible, None] * fractions
    ramp = start + np.minimum(1, reach / climbs[feasible, None]) * (end - start)
    cost = abs(heights - ramp).mean(axis=1) + MAXIMUM_GRADE * (runs[feasible] - span)
    for index in np.argsort(cost, kind="stable"):
        if not np.isfinite(cost[index]):
            break
        mid = (approach + centre) / 2 + shifts[index]
        course = shapely.LineString([source, approach, mid, centre])
        if course.is_simple and available.covers(course):
            return course, end
    return None
