"""Keep public footways continuous across closed service pavement."""

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
)

from .crossing_approaches import (
    _APPROACH_SPACING_M,
    _WALK_OPTIONS,
    _approach_mesh,
    _local_surfaces,
)
from .ground_crosswalks import _walk_can_cross
from .paved_walk_routes import find_paved_walk
from .pavement_junction_fit import JUNCTION_BUDGET
from .route_class import closed_service_road, route_class
from .walk_approach_grades import PASSAGE_WIDTH_M

# Limit the transition outside the pedestrian strip to a 1:3 slope.
_MAXIMUM_VERGE_GRADE = 1 / 3


def service_walk_courses(routes, extent):
    roads = [
        (part, width)
        for line, tags in routes
        if closed_service_road(tags) and (width := at_grade_width(tags))
        for part in shapely.get_parts(line)
        if part.intersects(extent)
    ]
    if not roads:
        return
    index = shapely.STRtree([axis for axis, _ in roads])
    for line, tags in routes:
        if route_class(tags) != "path" or not _walk_can_cross(tags):
            continue
        width = at_grade_width(tags)
        if not width or width <= PASSAGE_WIDTH_M:
            continue
        parts = shapely.get_parts(line.intersection(extent))
        for leg in shapely.get_segments(parts[shapely.get_type_id(parts) == 1]):
            spans = []
            for i in index.query(leg, "crosses"):
                axis, breadth = roads[i]
                for span in shapely.get_parts(
                    leg.intersection(axis.buffer(breadth / 2))
                ):
                    if span.geom_type == "LineString" and span.crosses(axis):
                        ends = shapely.get_point(span, [0, -1])
                        start, stop = sorted(shapely.line_locate_point(leg, ends))
                        if start > width and stop + width < leg.length:
                            spans.append((start - width, stop + width))
            if not spans:
                continue
            # First carry the walk through the gaps. If a gap is blocked,
            # independent contacts can still be recovered.
            if len(spans) > 1:
                yield (
                    substring(leg, min(a for a, _ in spans), max(b for _, b in spans)),
                    width,
                )
            for a, b in sorted(spans):
                yield substring(leg, a, b), width


def _direct_walk(course, surfaces):
    window = course.buffer(PASSAGE_WIDTH_M)
    local = _local_surfaces(surfaces, window, PAVED_WALK_MATERIALS)
    xyz = np.concatenate([v[f] for v, f, _ in local.values()]).reshape(-1, 3)
    mesh = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
    return (
        find_paved_walk(
            mesh,
            window,
            course.coords[0],
            course.coords[-1],
            **(_WALK_OPTIONS | {"maximum_traces": 1}),
        )
        is not None
    )


def fit_service_walk(course, width, surfaces, reserved):
    budget = JUNCTION_BUDGET.max_vertices * _APPROACH_SPACING_M**2
    if course.length * width > budget:
        return None
    strip = course.buffer(PASSAGE_WIDTH_M / 2)
    if strip.intersects(reserved) or _direct_walk(course, surfaces):
        return None
    # Preserve the ground if the pavement alone can absorb the change.
    # Otherwise fold the verge into the fit without adding any pavement.
    for breadth, soil in ((1.5 * width, ()), (2 * width, SOIL_MATERIALS)):
        if course.length * breadth > budget:
            return None
        fit = _approach_mesh(
            course,
            breadth,
            surfaces,
            reserved,
            soil,
            terminal_inset=0,
            surface_grade=_MAXIMUM_VERGE_GRADE,
        )
        if fit is None:
            continue
        staged, area = fit
        if area.covers(strip) and _direct_walk(course, surfaces | staged):
            return fit
    return None
