"""Fit mapped flights and flat landings before cutting them into terrain."""

import math
from collections import defaultdict, deque
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    path_material,
    path_width,
    route_area,
)

GROUND_LANDING_M = 1.5
GROUND_FLIGHT_LIMIT = 16
COMPACT_STAIR_WIDTH_M = 1.20
TURN_SETBACK_M = 0.50


@dataclass(frozen=True)
class StairPort:
    point: tuple
    edge: np.ndarray
    elevation: float


@dataclass(frozen=True)
class Stairway:
    treads: np.ndarray
    heights: np.ndarray
    footprint: shapely.Geometry
    material: str
    ports: tuple[StairPort, StairPort]
    sections: np.ndarray


def _level_cost(levels, target):
    # Count squared micrometres so mirrored flights stay tied despite
    # rounding in the interpolated heights. Keep the original levels.
    return np.rint((levels - target) ** 2 * 1e12)


def fit_riser_counts(heights, capacities, count, ceilings=None):
    if capacities.sum() < count:
        return None
    levels = np.linspace(heights[0], heights[-1], count + 1)
    cost = np.full(count + 1, np.inf)
    cost[0] = 0
    parents = np.empty((len(capacities), count + 1), dtype=int)
    for i, (capacity, target) in enumerate(zip(capacities, heights[1:], strict=True)):
        previous = cost
        if ceilings is not None:
            allowed = levels <= ceilings[i]
            previous[~allowed] = np.inf
        cost = _level_cost(levels, target)
        window = deque()
        for j in range(count + 1):
            while window and window[0] < j - capacity:
                window.popleft()
            while window and previous[window[-1]] >= previous[j]:
                window.pop()
            window.append(j)
            parents[i, j] = window[0]
            cost[j] += previous[window[0]]
        if ceilings is not None:
            cost[~allowed] = np.inf
    if not np.isfinite(cost[-1]):
        return None
    state = np.full(len(heights), count)
    for i in reversed(range(len(capacities))):
        state[i] = parents[i, state[i + 1]]
    return state, levels


def _bounded_counts(heights, capacities, levels, ceilings, rest, limit):
    """Minimize height error for one fixed riser count under flight limits.

    After each segment, future choices depend only on total rises and rises
    since the last landing. Keep the cheapest prefix for each pair. A rest
    consumes no rises and resets only the second coordinate.
    """
    count = len(levels) - 1
    cost = {(0, 0): 0.0}
    parents = []
    for i, capacity in enumerate(capacities):
        parent = {}
        following = {}
        errors = _level_cost(levels, heights[i + 1])
        ceiling = np.inf if ceilings is None else ceilings[i]
        for (total, used), value in cost.items():
            if levels[total] > ceiling:
                continue
            available = min(capacity, limit - used, count - total)
            for delta in range(available + 1):
                end = total + delta
                if levels[end] > ceiling:
                    continue
                key = (end, 0 if rest[i] else used + delta)
                candidate = value + errors[end]
                if candidate < following.get(key, np.inf):
                    following[key] = candidate
                    parent[key] = (total, used)
        if not following:
            return None
        parents.append(parent)
        cost = following
    last = min((key for key in cost if key[0] == count), key=cost.get, default=None)
    if last is None:
        return None
    state = np.full(len(heights), count)
    for i in reversed(range(len(parents))):
        last = parents[i][last]
        state[i] = last[0]
    return state


def riser_layout(heights, run, ceilings, rest=None, max_risers=None):
    rise = abs(heights[-1] - heights[0])
    if rise < 0.10:
        return None
    fewest = int(np.ceil(rise / 0.20))
    preferred = max(round(rise / 0.16), fewest)
    landings = (
        np.flatnonzero(rest & ~np.r_[False, rest[:-1]])
        if rest is not None
        else np.empty(0, dtype=int)
    )
    if max_risers is not None:
        preferred = min(preferred, max_risers * (len(landings) + 1))
    for count in range(preferred, fewest - 1, -1):
        depth = np.clip(0.63 - 2 * rise / count, 0.27, 0.40)
        capacities = (np.maximum(0, run) / depth).astype(int)
        if rest is not None:
            capacities[rest] = 0
        fit = fit_riser_counts(heights, capacities, count, ceilings)
        if fit is not None:
            if max_risers is not None and np.any(
                np.diff(np.r_[0, fit[0][landings], count]) > max_risers
            ):
                # The unrestricted minimum can hide a feasible distribution.
                state = _bounded_counts(
                    heights, capacities, fit[1], ceilings, rest, max_risers
                )
                if state is None:
                    continue
                return state, fit[1], depth
            return *fit, depth
    return None


def flight_sections(
    points,
    lengths,
    width,
    heights,
    ceiling=None,
    *,
    rest=None,
    max_risers=None,
    turn_setback=0.0,
):
    along = np.diff(points, axis=0) / lengths[:, None]
    side = along[:, [1, 0]] * [1, -1] * (0.5 * width)
    corner_length = 1 + (along[:-1] * along[1:]).sum(axis=1)
    # Bound the miter length even when the incident legs are very long.
    # The compact layout can use a tighter bend with a reserved landing.
    if np.any(corner_length < (0.125 if turn_setback else 0.25)):
        return None
    miter = np.vstack(
        (side[0], (side[:-1] + side[1:]) / corner_length[:, None], side[-1])
    )
    start = abs((miter[:-1] * along).sum(axis=1))
    end = lengths - abs((miter[1:] * along).sum(axis=1))
    if turn_setback:
        # Reserve flat pavement beyond the inside corner on both legs.
        # A short leg can belong entirely to the landing.
        if np.any(end - start < 0):
            return None
        start[1:] += turn_setback
        end[:-1] -= turn_setback
    ceilings = None
    if ceiling is not None:
        left, right = points + miter, points - miter
        ceilings = ceiling(
            shapely.polygons(
                np.stack((left[:-1], right[:-1], right[1:], left[1:]), axis=1)
            )
        )
    fit = riser_layout(heights, end - start, ceilings, rest, max_risers)
    if fit is None:
        return None
    state, levels, depth = fit
    corners, surfaces = [], []
    for i, risers in enumerate(np.diff(state)):
        offset = 0.5 * (start[i] + end[i] - risers * depth)
        stations = offset + depth * (np.arange(risers) + 0.5)
        centres = points[i] + stations[:, None] * along[i]
        left = np.vstack(
            (points[i] + miter[i], centres + side[i], points[i + 1] + miter[i + 1])
        )
        right = np.vstack(
            (points[i] - miter[i], centres - side[i], points[i + 1] - miter[i + 1])
        )
        corners.extend(np.stack((left[:-1], right[:-1], right[1:], left[1:]), axis=1))
        surfaces.extend(levels[state[i] : state[i + 1] + 1])
    return np.asarray(corners), np.asarray(surfaces)


def fit_stairway(
    line,
    width,
    height,
    material="sidewalk",
    *,
    ceiling=None,
    max_risers=None,
    turn_setback=0.0,
):
    points = np.asarray(line.coords)
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if not len(lengths) or np.any(lengths <= 1e-6):
        return None
    result = flight_sections(
        points,
        lengths,
        width,
        height(points),
        ceiling,
        max_risers=max_risers,
        turn_setback=turn_setback,
    )
    if result is None:
        return None
    return stairway_from_treads(points, *result, material)


def fit_counted_stairway(
    line,
    width,
    elevations,
    count,
    material="sidewalk",
    *,
    minimum_going=0.27,
    riser_range=(0.10, 0.20),
):
    points = np.asarray(line.coords)
    if (
        len(points) != 2
        or type(count) is not int
        or count < 1
        or not np.isfinite([width, minimum_going, *elevations, *riser_range]).all()
        or min(width, minimum_going, riser_range[0]) <= 0
    ):
        return None
    start, end = elevations
    rise = abs(end - start) / count
    if not riser_range[0] - 1e-9 <= rise <= riser_range[1] + 1e-9:
        return None
    direction = points[1] - points[0]
    length = np.linalg.norm(direction)
    required = (count - 1) * minimum_going
    if length <= 1e-6 or required > length + 1e-9:
        return None
    direction /= length
    side = direction[[1, 0]] * [1, -1] * (0.5 * width)
    margin = max(0, (length - required) / 2)
    stations = np.r_[0, np.linspace(margin, length - margin, count), length]
    centres = points[0] + stations[:, None] * direction
    left, right = centres + side, centres - side
    panels = np.diff(stations) > 1e-6
    corners = np.stack((left[:-1], right[:-1], right[1:], left[1:]), axis=1)
    heights = np.linspace(start, end, count + 1)[panels]
    return stairway_from_treads(
        points, corners[panels], heights, material, port_heights=elevations
    )


def fit_stairway_with_rest(
    line, width, bottom, top, material, *, rest_depth, max_risers
):
    points = np.asarray(line.coords)
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if not len(lengths) or np.any(lengths <= 1e-6) or max_risers <= 0:
        return None
    stations = np.r_[0.0, lengths.cumsum()]
    rest = None
    rise = abs(top - bottom)
    flights = max(
        1 + int(rise > 0.16 * max_risers),
        int(np.ceil(rise / (0.20 * max_risers))),
    )
    if flights > 1:
        run = stations[-1] / flights
        if rest_depth >= stations[-1] or (flights > 2 and rest_depth >= run):
            return None
        centres = run * np.arange(1, flights)
        lo, hi = centres - rest_depth / 2, centres + rest_depth / 2
        stations = np.unique(np.r_[stations, lo, hi])
        lengths = np.diff(stations)
        if np.any(lengths <= 1e-6):
            return None
        points = shapely.get_coordinates(shapely.line_interpolate_point(line, stations))
        rest = np.any((stations[:-1, None] >= lo) & (stations[1:, None] <= hi), axis=1)
    heights = np.interp(stations, [0, stations[-1]], [bottom, top])
    result = flight_sections(
        points, lengths, width, heights, rest=rest, max_risers=max_risers
    )
    return None if result is None else stairway_from_treads(points, *result, material)


def stairway_from_treads(points, corners, heights, material, port_heights=None):
    treads = shapely.polygons(corners)
    if not np.all(shapely.is_valid(treads)):
        return None
    treads = shapely.set_precision(treads, 1e-6)
    outline = shapely.union_all(treads)
    if (
        outline.geom_type != "Polygon"
        or np.any(shapely.is_empty(treads))
        or outline.area < shapely.area(treads).sum() - 1e-6
    ):
        return None
    ports = tuple(
        StairPort(tuple(point), np.round(edge, 6), float(height))
        for point, edge, height in zip(
            points[[0, -1]],
            (corners[0, :2], corners[-1, 2:]),
            heights[[0, -1]] if port_heights is None else port_heights,
            strict=True,
        )
    )
    sections = np.vstack((corners[:1, :2], corners[:, [3, 2]]))
    return Stairway(treads, heights, outline, material, ports, np.round(sections, 6))


def _longest_flight(stair):
    # A change of heading alone gives no rest. Require usable depth on
    # both sides of the level surface between two consecutive risers.
    cuts = np.flatnonzero(np.diff(stair.heights)) + 1
    lengths = np.linalg.norm(np.diff(stair.sections, axis=0), axis=2)
    stations = np.vstack((np.zeros(2), lengths.cumsum(axis=0)))
    depths = np.diff(stations[cuts], axis=0)
    rests = np.flatnonzero(np.all(depths >= GROUND_LANDING_M - 2e-6, axis=1)) + 1
    return np.diff(np.r_[0, rests, len(cuts)]).max()


def _level_end_turns(stair, line, width, height, crossings):
    if len(line.coords) < 3 or not any(port.point in crossings for port in stair.ports):
        return stair
    points = np.asarray(line.coords)
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    rest = np.zeros(len(lengths), dtype=bool)
    for end in (0, -1):
        port = stair.ports[end]
        if lengths[end] >= GROUND_LANDING_M or port.point not in crossings:
            continue
        seam = shapely.LineString(port.edge)
        rest[end] = any(walk.covers(seam) for walk in crossings[port.point])
    if not rest.any():
        return stair
    # Keep a shared short turn flat and redistribute its risers along the flight.
    result = flight_sections(points, lengths, width, height(points), rest=rest)
    if result is None:
        return stair
    joined = stairway_from_treads(points, *result, stair.material)
    if joined is None or _longest_flight(joined) > GROUND_FLIGHT_LIMIT:
        return stair
    return joined


def _ground_stairway(line, width, height, material):
    stair = fit_stairway(line, width, height, material)
    if stair is None or _longest_flight(stair) <= GROUND_FLIGHT_LIMIT:
        return stair
    # Keep the fitted end contacts and the existing stepped connection
    # if the available run cannot accommodate a replacement.
    divided = fit_stairway_with_rest(
        line,
        width,
        stair.ports[0].elevation,
        stair.ports[1].elevation,
        material,
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if divided is None or _longest_flight(divided) > GROUND_FLIGHT_LIMIT:
        return stair
    return divided


@dataclass(frozen=True, eq=False)
class GroundFlight:
    axis: shapely.LineString
    tags: dict
    stair: Stairway
    narrowed: bool


def station_rail_space(canopies, halls):
    return shapely.union_all([item.rail_space for item in (*canopies, *halls)])


def receiving_walks(features, ports, replaced=(), *, crossing_ports=None):
    """Match direct walk ends first, then candidate pavements spanning a port."""
    points = list(ports)
    index = shapely.STRtree(shapely.points(points))
    crossings = []
    for name, geom, tags in features:
        if name != "transportation" or tags.get("subclass") not in {
            "footway",
            "pedestrian",
        }:
            continue
        width = at_grade_width(tags)
        if width is None:
            continue
        lines = shapely.get_parts(geom)
        for i, j in index.query(lines, predicate="dwithin", distance=width / 2).T:
            line = lines[i]
            point = points[j]
            if (
                point not in ports
                or line.geom_type != "LineString"
                or shapely.normalize(line) in replaced
            ):
                continue
            coords = line.coords
            if coords[-1] == point:
                coords = coords[::-1]
            if coords[0] == point:
                segment = shapely.LineString(coords[:2])
                yield (
                    point,
                    route_area(segment, width),
                    path_material(tags),
                    np.subtract(coords[1], point),
                )
            elif crossing_ports is None or point in crossing_ports:
                crossings.append((point, line, width, tags))
    # Prefer an explicit topological connection over a crossing pavement.
    for point, line, width, tags in crossings:
        if point in ports:
            yield point, route_area(line, width), path_material(tags), None


def _turn_height(line, width, height, contacts):
    # At a right-angle exit the shared node is inside the turn. Match the
    # ground where the pedestrian actually leaves the landing instead.
    levels = {}
    for i, j in ((0, 1), (-1, -2)):
        point = line.coords[i]
        if len(contacts.get(point, ())) != 1:
            continue
        [(walk, direction)] = contacts[point]
        outward = np.subtract(point, line.coords[j])
        if (
            direction @ outward > 0
            or np.linalg.norm(direction) < width
            or not outward.any()
        ):
            continue
        outward /= np.linalg.norm(outward)
        side = outward[::-1] * [-1, 1]
        side *= np.sign(direction @ side)
        exit_xy = point + width * side + width / 4 * outward
        corner = point + width / 2 * side
        opening = shapely.LineString([corner, corner + width / 2 * outward])
        if walk.intersection(opening).length < PASSAGE_WIDTH_M or not walk.covers(
            shapely.Point(exit_xy)
        ):
            continue
        node, exit_z = height(np.array([point, exit_xy]))
        if abs(node - exit_z) > 0.12 * width / 2:
            levels[i] = exit_z
    if not levels:
        return height

    def adjusted(points):
        z = np.array(height(points), dtype=float)
        for i, value in levels.items():
            z[i] = value
        return z

    return adjusted


def ground_flights(features, domain, height, carried):
    """Fit each mapped flight once for building and terrain planning."""
    flights = [
        (line, tags)
        for name, geom, tags in features
        if name == "transportation" and tags.get("subclass") == "steps"
        for line in shapely.get_parts(geom)
        if line.geom_type == "LineString" and not line.is_empty and domain.covers(line)
    ]
    if not flights:
        return
    ports = {pt for line, _ in flights for pt in (line.coords[0], line.coords[-1])}
    contacts = defaultdict(list)
    short_turns = {
        a
        for line, _ in flights
        if len(line.coords) > 2
        for a, b in (line.coords[:2], line.coords[-1:-3:-1])
        if math.dist(a, b) < GROUND_LANDING_M
    }
    crossings = defaultdict(list)
    for point, walk, _, direction in receiving_walks(
        features, ports, crossing_ports=short_turns
    ):
        if direction is None:
            crossings[point].append(walk)
        else:
            contacts[point].append((walk, direction))
    for line, tags in sorted(flights, key=lambda row: -row[0].length):
        axis = shapely.normalize(shapely.set_precision(line, 1e-6))
        if axis in carried:
            continue
        width = at_grade_width(tags)
        if width is None:
            continue
        material = path_material(tags)
        grade = _turn_height(line, width, height, contacts)
        stair = _ground_stairway(line, width, grade, material)
        if stair is None and grade is not height:
            grade = height
            stair = _ground_stairway(line, width, grade, material)
        if stair is not None:
            stair = _level_end_turns(stair, line, width, grade, crossings)
        fitted_width = width
        if stair is None and len(line.coords) > 2 and width >= COMPACT_STAIR_WIDTH_M:
            if "width" not in tags:
                fitted_width = COMPACT_STAIR_WIDTH_M
            stair = fit_stairway(
                line, fitted_width, height, material, turn_setback=TURN_SETBACK_M
            )
            if stair is not None and _longest_flight(stair) > GROUND_FLIGHT_LIMIT:
                continue
        if stair is None or not domain.covers(stair.footprint):
            continue
        yield GroundFlight(axis, tags, stair, fitted_width < width)


def _centred_flight(flight, reduction_mm):
    """Keep every section centre, tread depth, riser and landing height."""
    if "width" in flight.tags or flight.narrowed:
        return flight
    stair = flight.stair
    width = at_grade_width(flight.tags)
    if width is None or width <= COMPACT_STAIR_WIDTH_M:
        return flight
    target = max(COMPACT_STAIR_WIDTH_M, width - reduction_mm / 1000)
    centre = stair.sections.mean(axis=1, keepdims=True)
    edges = centre + (stair.sections - centre) * (target / width)
    corners = np.concatenate((edges[:-1], edges[1:, ::-1]), axis=1)
    fitted = stairway_from_treads(
        np.array([p.point for p in stair.ports]),
        corners,
        stair.heights,
        stair.material,
        [p.elevation for p in stair.ports],
    )
    if fitted is None or not stair.footprint.buffer(CONTACT_TOLERANCE_M).covers(
        fitted.footprint
    ):
        return None
    return GroundFlight(flight.axis, flight.tags, fitted, True)


def _separate_flights(first, second):
    """Minimize peak default width loss in mm for fixed, centred sections."""
    if first.axis.intersects(second.axis):
        return None
    # Each section contracts into itself. For a given loss budget,
    # shrinking both by that much gives the smallest two footprints.
    low = 0
    high = int(np.ceil(1000 * (path_width({}) - COMPACT_STAIR_WIDTH_M)))
    best = None
    while low < high:
        trial = (low + high + 1) // 2
        a, b = (_centred_flight(item, trial) for item in (first, second))
        if (
            a is None
            or b is None
            or a.stair.footprint.dwithin(b.stair.footprint, CONTACT_TOLERANCE_M)
        ):
            low = trial
        else:
            best = a, b
            high = trial - 1
    return best


def select_ground_flights(flights, water, rail_space, carried):
    candidates = []
    displaced = set()
    for flight in flights:
        if flight.axis in carried:
            continue
        footprint = flight.stair.footprint
        if rail_space.intersects(footprint):
            displaced.add(flight.axis)
        elif not water.intersects(footprint):
            candidates.append(flight)

    # Solve isolated pairs together. In larger groups keep the existing
    # selection order so a recovered flight cannot displace a third stair.
    index = shapely.STRtree([f.stair.footprint for f in candidates])
    accepted = []
    for i, flight in enumerate(candidates):
        area = flight.stair.footprint
        neighbours = index.query(area, "intersects")
        if len(neighbours) == 2:
            j = next(k for k in neighbours if k != i)
            other = candidates[j]
            if j > i and len(index.query(other.stair.footprint, "intersects")) == 2:
                pair = _separate_flights(flight, other)
                if pair is not None:
                    flight, candidates[j] = pair
        if any(
            other.stair.footprint.intersects(flight.stair.footprint)
            for other in accepted
        ):
            continue
        accepted.append(flight)
        if flight.narrowed:
            displaced.add(flight.axis)
    return accepted, displaced


def local_stairways(
    features, domain, water, height, *, carried, rail_space, flights=None
):
    if flights is None:
        flights = ground_flights(features, domain, height, carried)
    selected, displaced = select_ground_flights(flights, water, rail_space, carried)
    return [item.stair for item in selected], displaced


def draw_suspended_stair(meshes, stair, depth):
    sections, z = stair.sections, stair.heights
    xy = np.stack((sections[:-1], sections[1:]), axis=1)
    above = np.broadcast_to(z[:, None, None, None], (*xy.shape[:-1], 1))
    treads = np.concatenate((xy, above), axis=-1).reshape(-1, 3)
    tread = 4 * np.arange(len(z))[:, None]
    faces = (tread + [0, 2, 3, 0, 3, 1]).reshape(-1, 3)
    meshes.add(stair.material, treads, faces)
    before = np.r_[stair.ports[0].elevation, z]
    after = np.r_[z, stair.ports[-1].elevation]
    rising = before != after
    cuts = sections[rising]
    low = np.dstack((cuts, np.repeat(before[rising, None], 2, axis=1)))
    high = np.dstack((cuts, np.repeat(after[rising, None], 2, axis=1)))
    walls = np.concatenate((low, high), axis=1).reshape(-1, 3)
    quads = 4 * np.arange(len(cuts))[:, None] + [0, 2, 1, 1, 2, 3]
    meshes.add(stair.material, walls, quads.reshape(-1, 3))
    smooth = np.r_[z[0], (z[:-1] + z[1:]) / 2, z[-1]] - depth
    below = np.c_[sections.reshape(-1, 2), np.repeat(smooth, 2)]
    bed = 2 * np.arange(len(z))[:, None] + len(treads)
    soffit = (bed + [0, 3, 2, 0, 1, 3]).reshape(-1, 3)
    a, b, c, d = (tread + np.arange(4)).T
    lo, ro, le, re = (bed + np.arange(4)).T
    sides = np.c_[a, lo, le, a, le, c, b, d, re, b, re, ro].reshape(-1, 3)
    meshes.add("bridge deck", np.vstack((treads, below)), np.vstack((soffit, sides)))


def draw_stair_risers(meshes, stairs):
    for stair in stairs:
        changes = np.flatnonzero(np.diff(stair.heights))
        edges = shapely.intersection(stair.treads[changes], stair.treads[changes + 1])
        for i, edge in zip(changes, edges, strict=True):
            xy = shapely.get_coordinates(edge)
            if len(xy) == 2:
                face = np.column_stack((xy, np.full(2, stair.heights[i])))
                vertical_faces(meshes, "sidewalk", face[None], stair.heights[i + 1])
