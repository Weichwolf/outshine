"""Choose a through path from a level crossing to the scene boundary."""

from collections import defaultdict

import numpy as np
import shapely
from shapely.ops import substring

from .rail_inferred_turnouts import inferred_turnouts
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, course_ends, join_track_axes
from .route_tiles import geography


def boundary_exits(courses, extent, design_for, recipe):
    """Index outgoing legs at mapped forks and at unambiguous missing switches."""
    ends = course_ends(courses)
    exits = defaultdict(list)
    for node, arms in ends.items():
        if len(arms) < 2 or node.domain != ("rail", 0, "", "", False):
            continue
        for i, side in arms:
            line = courses[i][1]
            if side:
                line = line.reverse()
            if extent.covers(line) or not extent.contains(
                shapely.Point(line.coords[0])
            ):
                continue
            design = design_for(line)
            if design is not None and design.track == recipe:
                exits[line.coords[0]].append(line)
    for turn in inferred_turnouts(courses, ends, design_for):
        if turn.recipe != recipe or not extent.contains(turn.joint):
            continue
        station = turn.stock.project(turn.joint)
        for end in (0, turn.stock.length):
            leg = substring(turn.stock, station, end)
            if not extent.covers(leg):
                exits[turn.tip.coords[0]].append(leg)
    return exits


def through_axes(axis, exits, inner, recipe):
    for leg in exits.get(axis.coords[-1], ()):
        pivot = leg.coords[0]
        incoming = np.subtract(pivot, axis.coords[-2])
        outgoing = np.subtract(leg.coords[1], pivot)
        scale = np.linalg.norm(incoming) * np.linalg.norm(outgoing)
        if scale == 0 or incoming @ outgoing < scale * np.cos(
            np.deg2rad(recipe.maximum_turn_deg)
        ):
            continue
        stem = np.array([pivot, *axis.coords[-2::-1]])
        joined = join_track_axes(stem, np.asarray(leg.coords), ALIGNMENT_ALLOWANCE_M)
        if joined is None:
            continue
        for line in shapely.get_parts(joined[0].intersection(inner)):
            if (
                line.geom_type == "LineString"
                and line.coords[0] == axis.coords[0]
                and line.length > axis.length
            ):
                yield line


def crossing_roads(graph, project):
    lines = []
    for path in graph.paths:
        if path.attributes.domain != ("land", 0, "", "", False):
            continue
        if path.attributes.kind not in {
            "path",
            "track",
            "service",
            "minor",
            "tertiary",
        }:
            continue
        xy = project(*np.asarray([geography(n.point) for n in path.nodes]).T)
        if len(xy) >= 2:
            lines.append(shapely.LineString(xy))
    return shapely.STRtree(lines)


def crossing_windows(axis, roads, reach):
    """Only open paving at transverse ground-level contacts along the continuation."""
    for i in roads.query(axis, "crosses"):
        road = roads.geometries[i]
        contact = road.intersection(axis)
        if contact.geom_type != "Point":
            continue
        station = road.project(contact)
        ends = [road.interpolate(max(0, station + delta)) for delta in (-reach, reach)]
        if all(
            axis.distance(end) > max(ALIGNMENT_ALLOWANCE_M, contact.distance(end) * 0.5)
            for end in ends
        ):
            yield contact.buffer(reach)
