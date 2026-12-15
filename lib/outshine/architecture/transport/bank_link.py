"""Keep a hillside street and the public walk beside it together to the next crossing."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.terrain.ground_surface import route_area

from .bank_junction import _grades
from .bank_walk import (
    KerbApproach,
    _branch,
    _corridor,
    _exit,
    _fork,
    _panel,
    _section,
    _strip,
)
from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS
from .stair_continuations import _eligible
from .stairs import GROUND_FLIGHT_LIMIT, GROUND_LANDING_M, fit_counted_stairway


def _outlet(bend, tip, start, width, level, material, height, paths):
    length = np.linalg.norm(tip - bend)
    along = (tip - bend) / length
    side = _section(start, along, width)
    axis = shapely.LineString([bend, tip])
    for branch, t, w in paths:
        if (
            w != width
            or not _eligible(t)
            or len(branch.coords) != 2
            or not width / 2 < branch.length < width
        ):
            continue
        a, b = np.array(branch.coords)
        if axis.distance(shapely.Point(a)) > axis.distance(shapely.Point(b)):
            a, b = b, a
        if (
            not axis.dwithin(shapely.Point(a), width / 2)
            or (a - bend) @ along < 2 * width
        ):
            continue
        outward = (b - a) / branch.length
        if abs(outward @ along) > 0.35:
            continue
        links = [
            (other, np.array(q))
            for other, t, w in paths
            if other is not branch
            and len(other.coords) == 2
            and w == width
            and _eligible(t)
            for n, q in [other.coords, other.coords[::-1]]
            if np.linalg.norm(n - b) < 1e-6
        ]
        if len(links) != 1:
            continue
        link_path, dest = links[0]
        direction = (dest - b) / link_path.length
        if direction @ outward < 0.9 or link_path.length < 3 * width:
            continue
        # Keep the bend level, then match the entire free edge rather
        # than leaving a step on either side of the outgoing path.
        end_side = b + width / 5 * direction
        rim = _section(end_side, direction, width)
        z = height(np.linspace(*rim, 33))
        if not np.isfinite(z).all():
            continue
        low = (z.max() + z.min()) / 2
        count = int(np.ceil((level - low) / 0.2))
        if not 2 <= count <= GROUND_FLIGHT_LIMIT:
            continue
        end = start + (0.06 + (count - 1) * 0.27) * along
        if (a - end) @ along < GROUND_LANDING_M + width / 2:
            continue
        link = shapely.LineString([start, end])
        flight = fit_counted_stairway(link, width, (level, low), count, material)
        if flight is None:
            continue
        port = flight.ports[-1].edge
        rest = _section(bend + ((a - bend) @ along + width) * along, along, width)
        depth = width / 10
        if np.ptp(z) > 2 * depth * MAXIMUM_GRADE:
            continue
        mouth = rim - depth * direction
        side_exit = _exit(mouth, rim, low, material, direction, height)
        area = _strip(port, rest).union(
            route_area(shapely.LineString([a, b, end_side - depth * direction]), width)
        )
        if not area.boundary.buffer(2e-6).covers(shapely.LineString(mouth)):
            continue
        landing = _panel(
            area, [port, rest, mouth], low, material, end, np.zeros(2), port
        )
        for reach in np.arange(
            width, min(length - (rest[0] - bend) @ along, 8 * width), width / 4
        ):
            last = rest + reach * along
            z = height(np.linspace(*last, 33))
            if np.isfinite(z).all() and np.max(abs(z - low)) <= reach * MAXIMUM_GRADE:
                return (
                    (
                        flight,
                        (
                            landing,
                            side_exit,
                            _exit(rest, last, low, material, along, height),
                        ),
                        link,
                    ),
                    side,
                    (branch, link_path),
                )


def _tie(edge, axis, normal, table, pavement, height):
    # Follow both kerbs past the crossing up to the next junction.
    span = np.linalg.norm(edge[1] - edge[0])
    for run in np.arange(span, span / 2, -span / 100):
        centre = edge.mean(axis=0) + run * axis
        ray = shapely.LineString([centre - span * normal, centre + 2 * span * normal])
        cut = ray.intersection(pavement)
        if cut.geom_type != "LineString" or abs(cut.length - span) > 1e-5:
            continue
        last = np.array(cut.coords)[[0, -1]]
        rim = shapely.MultiLineString(list(zip(edge, last, strict=True)))
        if not pavement.boundary.buffer(3e-6).covers(rim):
            continue
        direction = last.mean(axis=0) - edge.mean(axis=0)
        direction /= np.linalg.norm(direction)
        panel = KerbApproach(
            _strip(edge, last),
            shapely.LineString(),
            table.heights(edge[:1])[0],
            0,
            "road",
            edge[0],
            table.gradient,
            rim,
            direction,
            axis,
            last,
            height,
        )
        if _grades(panel, GRADE_LIMITS["minor"]):
            return panel
        return


def _landing(
    corner, approach, normal, width, bend, entry, level, material, table, stop, last
):
    # A curved kerb changes height across the width of the crossing.
    # Finish the slope at the walk edge before the level stair landing.
    direction, lip = approach
    opening_y = ((bend - entry[1]) @ normal - width / 2) / 2
    if opening_y <= 0:
        return
    runs = ((lip - entry[1]) @ normal - opening_y) / (direction @ normal)
    opening = (lip - runs[:, None] * direction)[[0, -1]]
    apron = _fork(
        opening, approach, -normal, level, np.zeros(2), material, table.heights
    )
    if not _grades(apron, MAXIMUM_GRADE) or not corner.buffer(2e-6).covers(
        apron.footprint
    ):
        return
    bottom_area = corner.difference(apron.footprint, grid_size=1e-6)
    if bottom_area.geom_type != "Polygon":
        return
    bottom = _panel(
        bottom_area, [stop, last, opening], level, material, bend, np.zeros(2), last
    )
    return bottom, apron


def link_street(
    arm, access, receiver, walk, crossing, width, pavement, occupied, height, paths
):
    """Replace the dip between two kerb connections with one shared grade."""
    fork = next((p for p in receiver[1] if isinstance(p, KerbApproach)), None)
    if fork is None or len(crossing.coords) != 2:
        return
    axis = arm.direction
    origin = arm.start
    points = np.asarray(walk.coords)
    ends = np.asarray(crossing.coords)
    if np.linalg.norm(ends[0] - fork.start) > np.linalg.norm(ends[1] - fork.start):
        ends = ends[::-1]
    if np.linalg.norm(ends[0] - fork.start) > 2 * width:
        return
    bend = ends[1]
    match = np.flatnonzero(np.linalg.norm(points - bend, axis=1) < 1e-6)
    if len(match) != 1 or not 0 < match[0] < len(points) - 1:
        return
    a, _, b = points[match[0] - 1 : match[0] + 2]
    if (b - a) @ axis < 0:
        a, b = b, a
    if (
        min(np.linalg.norm(bend - a), np.linalg.norm(b - bend)) <= width
        or (a - origin) @ axis > 0
    ):
        return
    along = (bend - a) / np.linalg.norm(bend - a)
    onward = (b - bend) / np.linalg.norm(b - bend)
    if min(along @ axis, onward @ axis) < 0.97:
        return
    normal = axis[::-1] * [1, -1]
    if (bend - origin) @ normal < 0:
        normal = -normal
    first = np.array([line.coords[0] for line in arm.rim.geoms])
    if (first[1] - first[0]) @ normal < 0:
        first = first[::-1]
    span = np.linalg.norm(first[1] - first[0])
    if np.ptp(first @ axis) > 1e-5 or (bend - origin) @ axis < 3 * span:
        return
    fall = arm.gradient @ normal
    if not -MAXIMUM_GRADE <= fall < 0:
        return

    def section(x):
        centre = origin + x * axis
        return np.array([centre - span * normal, centre + 2 * span * normal])

    x = (bend - origin) @ axis
    low = x - width
    # Include both kerb openings before the outer transition begins.
    approach = _branch(crossing, -normal, width, pavement)
    if approach is None:
        return
    high = (
        max(x + width / 2, np.max((np.vstack([fork.lip, approach[1]]) - origin) @ axis))
        + 0.01
    )
    strip = _strip(section(low), section(high))
    table_area = pavement.intersection(strip)
    if table_area.geom_type != "Polygon" or table_area.interiors:
        return
    entry = section(low)[0] + np.array([span / 2, 1.5 * span])[:, None] * normal
    cut = shapely.LineString(section(high)).intersection(pavement)
    if cut.geom_type != "LineString" or abs(cut.length - span) > 0.1:
        return
    edge = np.array(cut.coords)[[0, -1]]
    if not table_area.boundary.buffer(2e-6).covers(
        shapely.MultiLineString([entry, edge, fork.lip])
    ):
        return
    # Leave some grade for the skew of the kerb across the approach.
    z = fork.elevation - 0.05 * shapely.LineString(fork.lip).distance(
        shapely.Point(fork.start)
    )
    table = _panel(
        table_area, [entry, edge, fork.lip], z, "road", entry[0], normal * fall
    )
    adjusted = replace(fork, terrain=table.heights)
    if not _grades(adjusted, MAXIMUM_GRADE):
        return
    tie = _tie(edge, axis, normal, table, pavement, height)
    if tie is None:
        return
    level = table.heights(entry[1:])[0]
    initial = access[1][0].elevation
    slope = (level - initial) / low
    if abs(slope) > MAXIMUM_GRADE or abs(arm.heights(first[1:])[0] - initial) > 1e-6:
        return
    road = _panel(
        _strip(first, entry),
        [first, entry],
        initial,
        "road",
        first[1],
        slope * axis + fall * normal,
    )
    if not pavement.boundary.buffer(2e-6).covers(road.rim):
        return

    def mouth(at):
        hit = shapely.LineString(section(at)).intersection(route_area(walk, width))
        if hit.geom_type == "LineString" and abs(hit.length - width) < 0.03:
            return np.array(hit.coords)[[0, -1]]

    start = mouth(0)
    stop = mouth(low)
    if start is None or stop is None:
        return
    area = _corridor(start, stop, axis, normal, width, occupied)
    if area is None:
        return
    material = access[0].material
    path = _panel(area, [start, stop], initial, material, first[1], axis * slope)
    tip = bend + width * 0.65 * onward
    result = _outlet(bend, b, tip, width, level, material, height, paths)
    if not result:
        return
    outlet, last, branch = result
    corner = route_area(
        shapely.LineString([stop.mean(axis=0) - width * along, bend, tip]), width
    )
    corner = (
        corner.difference(_strip(section(0), section(low)))
        .union(route_area(crossing, width))
        .difference(pavement)
    )
    corner = next(
        (p for p in shapely.get_parts(corner) if p.dwithin(shapely.Point(bend), 1e-6)),
        None,
    )
    if corner is None or not corner.boundary.buffer(2e-6).covers(
        shapely.MultiLineString([stop, last])
    ):
        return
    joined = _landing(
        corner, approach, normal, width, bend, entry, level, material, table, stop, last
    )
    if not joined:
        return
    bottom, apron = joined
    # Grade the verge with the adjoining walk so that two raised
    # ribbons do not enclose a trench. Omit walls at internal seams.
    gap = _strip(
        np.array([first[1], start.mean(axis=0)]),
        np.array([entry[1], stop.mean(axis=0)]),
    ).difference(area, grid_size=1e-6)
    if gap.geom_type != "Polygon" or gap.interiors:
        return
    verge = replace(path, material="ground", footprint=gap, rim=shapely.LineString())
    corner_gap = _strip(
        np.array([entry[1], stop.mean(axis=0)]),
        np.array([entry[1], stop.mean(axis=0)]) + width * axis,
    ).difference(corner, grid_size=1e-6)
    if corner_gap.geom_type != "Polygon" or corner_gap.interiors:
        return
    end_verge = replace(
        bottom, material="ground", footprint=corner_gap, rim=shapely.LineString()
    )
    apron = replace(apron, rim=apron.rim.difference(corner_gap.buffer(4e-6)))
    path = replace(path, rim=path.rim.difference(gap.buffer(4e-6)))
    road = replace(road, rim=road.rim.difference(gap.buffer(4e-6)))
    bottom = replace(
        bottom, rim=bottom.rim.difference(corner_gap.union(table_area).buffer(4e-6))
    )
    table = replace(
        table, rim=table.rim.difference(corner_gap.union(corner).buffer(4e-6))
    )
    updated = (
        receiver[0],
        tuple(adjusted if p is fork else p for p in receiver[1]),
        receiver[2],
    )
    return (
        updated,
        outlet,
        [road, table, tie, path, bottom, apron, verge, end_verge],
        branch,
    )
