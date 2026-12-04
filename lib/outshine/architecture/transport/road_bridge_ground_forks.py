"""Lay out a road bridge through its first mapped ground junction."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import route_area

from .bridge_approaches import road_tie_in
from .road_bridges import APPROACH_SLOPE_SAMPLE_M
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions
from .shared_carriageway_decks import BridgeLayout


@dataclass(frozen=True, slots=True)
class RoadBridgeGroundApproaches:
    layout: BridgeLayout
    approaches: tuple[shapely.LineString, ...]
    landings: tuple
    ground_pavement: shapely.Geometry
    coupled: bool = False


def _end_edge(axis, width):
    first, last = np.asarray(axis.coords)[-2:]
    forward = (last - first) / np.linalg.norm(last - first)
    return shapely.LineString(
        last + np.outer([-width / 2, width / 2], forward[::-1] * [-1, 1])
    )


def _layout(axis, tags, direct, fork):
    width = carriageway_width(tags)
    end_routes = tuple(
        substring(arm.axis, 0, arm.axis.length - APPROACH_SLOPE_SAMPLE_M)
        for arm in fork.junction
    )
    if any(
        course.length <= arm.width
        for course, arm in zip(end_routes, fork.junction, strict=True)
    ):
        return
    branch_widths = tuple(arm.width for arm in fork.junction)
    approaches = fork.road.axis
    junction = shapely.Point(approaches.coords[-1])
    junction_pad = junction.buffer(width / 2, quad_segs=8)
    branch_paving = tuple(
        route_area(branch, size)
        for branch, size in zip(end_routes, branch_widths, strict=True)
    )
    if any(not branch.dwithin(junction, 2e-6) for branch in end_routes):
        return
    for run in (4 * width, 5 * width, 6 * width):
        tail = road_tie_in(direct.road.axis, width, run)
        if tail is None:
            continue
        trunk = shapely.remove_repeated_points(
            shapely.LineString(
                [*tail.coords[:0:-1], *axis.coords, *approaches.coords[1:]]
            ),
            tolerance=1e-7,
        )
        if not trunk.is_simple:
            continue
        footprint = shapely.union_all(
            [route_area(trunk, width), *branch_paving, junction_pad], grid_size=1e-7
        )
        anchors = (
            _end_edge(tail, width),
            *(
                _end_edge(branch, size)
                for branch, size in zip(end_routes, branch_widths, strict=True)
            ),
        )
        if footprint.geom_type != "Polygon" or any(
            anchor.difference(footprint.boundary.buffer(2e-6)).length > 2e-6
            for anchor in anchors
        ):
            continue
        approaches_paving = shapely.union_all(
            [
                route_area(tail, width),
                route_area(approaches, width),
                *branch_paving,
                junction_pad,
            ],
            grid_size=1e-7,
        )
        extensions = (tail, *end_routes)
        yield RoadBridgeGroundApproaches(
            BridgeLayout(
                footprint,
                (trunk, *end_routes),
                np.asarray(
                    [GRADE_LIMITS[tags["class"]], *(arm.grade for arm in fork.junction)]
                ),
                anchors,
                tuple(shapely.Point(road.coords[0]) for road in extensions),
                extensions,
            ),
            (tail, approaches, *end_routes),
            ((junction, approaches_paving.intersection(junction.buffer(width))),),
            approaches_paving,
        )


def road_bridge_ground_forks(axis, tags, approaches, extent):
    if tags["class"] not in {"motorway", "trunk"} or not axis.intersects(extent):
        return
    directions = route_directions(tags)
    if len(directions) != 1:
        return
    if -1 in directions:
        axis = axis.reverse()
    points = np.round(np.asarray(axis.coords)[[0, -1]], 6)
    first, last = (approaches.get((tags["layer"], tuple(xy))) for xy in points)
    if first is None or last is None or not (first.entry and last.exit):
        return
    width = carriageway_width(tags)
    if any(
        approach.road is None or abs(approach.road.width - width) > 2e-6
        for approach in (first, last)
    ):
        return
    options = ((axis, first, last), (axis.reverse(), last, first))
    for oriented, direct, branch in sorted(
        options, key=lambda row: row[2].road.axis.length
    ):
        if len(branch.junction) == 2:
            yield from _layout(oriented, tags, direct, branch)
