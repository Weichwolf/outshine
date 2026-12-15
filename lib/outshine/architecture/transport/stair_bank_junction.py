"""Carry a raised walk around a bend and share the turn with a street stair."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import PASSAGE_WIDTH_M, path_material, route_area

from .passage_pavement import MAXIMUM_GRADE
from .stair_continuations import ExitApron, _eligible
from .stair_walk_profile import MAX_CUT_FILL_M, WalkPanel
from .stairs import GROUND_FLIGHT_LIMIT, fit_counted_stairway


def _arms(paths, source, coords, width):
    bend, end = np.asarray(coords[1:3])
    # A clipped side arm may stop short of the axis. Require pavement contact.
    run = shapely.LineString([bend, end])
    exits, sides = [], []
    if len(coords) > 3:
        exits.append((source, np.array(coords[3]), None))
    for line, tags, w in paths:
        if line is source or w != width or not _eligible(tags):
            continue
        for a, b in ((0, 1), (-1, -2)):
            node = np.array(line.coords[a])
            if np.linalg.norm(node - end) < 1e-6:
                exits.append((line, np.array(line.coords[b]), path_material(tags)))
            elif run.distance(shapely.Point(node)) < width / 2:
                sides.append(
                    (line, node, np.array(line.coords[b]), path_material(tags))
                )
    if len(exits) == len(sides) == 1 and exits[0][0] is not sides[0][0]:
        yield exits[0], sides[0]


def _side_flight(side, pavement, width, target, height):
    _, node, other, material = side
    approach = shapely.LineString([node, other])
    if (
        approach.length < width
        or not pavement.covers(shapely.Point(other))
        and not approach.crosses(pavement)
    ):
        return
    along = (node - other) / approach.length
    offset = along[::-1] * [1, -1] * width / 2
    lip = []
    for shift in [offset, -offset]:
        ray = shapely.LineString([node + shift, other + shift])
        hits = shapely.get_coordinates(ray.intersection(pavement.boundary))
        if not len(hits):
            return
        lip.append(hits[np.argmin(np.linalg.norm(hits - node, axis=1))])
    lip = np.array(lip)
    curb = shapely.LineString(lip)
    if curb.length < width - 1e-6 or not pavement.boundary.buffer(2e-6).covers(curb):
        return
    # Square the flight to the street. A skewed first tread would spend
    # part of the available going on the longer side of the approach.
    tangent = np.subtract(*lip) / curb.length
    normal = tangent[::-1] * [1, -1]
    if normal @ along > 0:
        normal = -normal
    centre = lip.mean(axis=0)
    lip = centre + np.array([tangent, -tangent]) * (width / 2)
    z = height(np.linspace(*lip, 17))
    if not np.isfinite(z).all():
        return
    bottom = (z.min() + z.max()) / 2
    apron = max(width / 3, np.ptp(z) / (2 * MAXIMUM_GRADE))
    start = centre - normal * apron
    count = int(np.ceil((target - bottom) / 0.2))
    if count < 2 or count > GROUND_FLIGHT_LIMIT:
        return
    available = (start - node) @ normal
    # Keep a positive strip on both landings for the end risers.
    going = 0.27
    run = going * (count - 1) + 0.06
    if run > available:
        return
    end = start - normal * run
    # Preserve the whole walking strip on the source approach after
    # squaring the stair to the street.
    if abs((node - centre) @ tangent) > (width - PASSAGE_WIDTH_M) / 2:
        return
    if (node - end) @ along < -1e-6:
        return
    axis = shapely.LineString([start, end])
    stair = fit_counted_stairway(
        axis, width, (bottom, target), count, material, minimum_going=going
    )
    if stair is None:
        return
    edge = np.asarray(stair.ports[0].edge)
    if (edge[0] - start) @ offset < 0:
        edge = edge[::-1]
    entry = ExitApron(
        shapely.Polygon([*edge, *lip[::-1]]),
        shapely.LineString(edge),
        bottom,
        apron,
        material,
        lip.mean(axis=0),
        normal,
        height,
    )
    yield stair, axis, entry


def _turn_panel(start, bend, end, finish, width, stair, entry, level, material):
    # Include the whole branch mouth, even if its centreline ends in the
    # near half of the main walk. Keep the far half open past the flight.
    run = shapely.LineString([start.mean(axis=0), bend, end, finish.mean(axis=0)])
    base = route_area(run, width)
    port = shapely.LineString(stair.ports[-1].edge)
    landing = shapely.union_all(
        [base, shapely.MultiPoint([*port.coords, bend, end]).convex_hull],
        grid_size=1e-6,
    )
    landing = landing.difference(stair.footprint.union(entry.footprint), grid_size=1e-6)
    if landing.geom_type != "Polygon" or not landing.is_valid or landing.interiors:
        return
    cuts = shapely.MultiLineString([start, finish, port])
    if not landing.boundary.buffer(3e-6).covers(cuts):
        return
    if not landing.buffer(2e-6).covers(
        run.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat")
    ):
        return
    rim = landing.boundary.difference(cuts.buffer(2e-6))
    yield WalkPanel(landing, port, level, width, material, bend, np.zeros(2), rim)


def bank_junction(line, coords, paths, upper, width, pavement, height):
    if len(coords) < 3:
        return
    _, bend, end = np.asarray(coords[:3])
    for outgoing, side in _arms(paths, line, coords, width):
        continuation, next_point, material = outgoing
        material = material or upper.material
        delta = next_point - end
        length = np.linalg.norm(delta)
        if length < width * 0.9 or np.linalg.norm(end - bend) < 2 * width:
            continue
        along = delta / length
        start = np.array(upper.edge.coords)
        finish = upper.rim + np.array([1, -1])[:, None] * (start[0] - start[1]) / 2
        distance = np.linalg.norm(upper.rim - start.mean(axis=0))
        # Centre the transition on the full receiving edge. Sampling the
        # axis at the turn makes the uphill half of the exit much steeper.
        departure = end + along * (PASSAGE_WIDTH_M / 2)
        reach = min(length - PASSAGE_WIDTH_M / 2, width)
        offset = along[::-1] * [1, -1] * width / 2
        edge = departure + np.array([offset, -offset])
        lip = edge + reach * along
        levels = height(np.linspace(*lip, 17))
        level = (levels.min() + levels.max()) / 2
        if (
            not np.isfinite(level)
            or abs(level - upper.elevation) > distance * MAXIMUM_GRADE
        ):
            continue
        slope = (level - upper.elevation) / distance
        graded = WalkPanel(
            upper.footprint,
            upper.edge,
            upper.elevation,
            distance,
            upper.material,
            start.mean(axis=0),
            upper.direction * slope,
            shapely.MultiLineString([[start[0], finish[0]], [start[1], finish[1]]]),
        )
        blend = ExitApron(
            shapely.Polygon([*edge, *lip[::-1]]),
            shapely.LineString(edge),
            level,
            reach,
            material,
            lip.mean(axis=0),
            along,
            height,
        )
        for stair, axis, entry in _side_flight(side, pavement, width, level, height):
            for turn in _turn_panel(
                finish, bend, end, edge, width, stair, entry, level, upper.material
            ):
                panels = (graded, turn, blend, entry)
                area = shapely.union_all(
                    [stair.footprint, *(p.footprint for p in panels)], grid_size=1e-6
                )
                if area.geom_type != "Polygon" or area.interiors:
                    continue
                if any(
                    other is not line
                    and other is not side[0]
                    and other is not continuation
                    and other.dwithin(area, w / 2)
                    and area.intersects(route_area(other, w))
                    for other, _, w in paths
                ):
                    continue
                for panel in panels:
                    xy = shapely.get_coordinates(panel.footprint.segmentize(0.25))
                    z = height(xy)
                    dz = panel.heights(np.column_stack([xy, z])) - z
                    if not np.isfinite(dz).all() or abs(dz).max() > MAX_CUT_FILL_M:
                        break
                else:
                    yield stair, axis, (graded, turn, blend), entry
