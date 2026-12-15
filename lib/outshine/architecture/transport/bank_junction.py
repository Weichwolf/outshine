"""Fit a through street between pedestrian crossings flanking a side street."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import at_grade_width, path_material, route_area

from .bank_walk import KerbApproach, _exit, _panel, _section, _strip
from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS
from .route_class import NON_PUBLIC
from .stair_continuations import _eligible
from .stair_walk_profile import WalkPanel
from .stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    fit_counted_stairway,
    fit_stairway_with_rest,
)


def _connections(paths, near, spur, width):
    candidates = [
        line
        for line, t, w in paths
        if abs(w - width) < 1e-6 and _eligible(t) and path_material(t) == near.material
    ]
    for crossing in candidates:
        if (
            crossing is spur
            or len(crossing.coords) != 2
            or crossing.distance(shapely.Point(near.rim)) > width / 2
        ):
            continue
        ends = []
        for path in (crossing, spur):
            points = np.array(path.coords)
            ends.append(points[np.argmax((points - near.rim) @ near.direction)])
        for walk in candidates:
            if walk is crossing or walk is spur:
                continue
            if all(walk.dwithin(shapely.Point(point), width / 2) for point in ends):
                yield crossing, walk, np.array(ends)


def _stairs(walk, node, axis, normal, station, z, sign, width, material, height):
    point = node + station * axis
    ray = shapely.LineString([point, point + 12 * normal])
    hit = walk.intersection(ray)
    if hit.geom_type != "Point" or hit.is_empty:
        return
    centre = np.array(hit.coords[0])
    for a, b in pairwise(walk.coords):
        if hit.dwithin(shapely.LineString([a, b]), 1e-6):
            break
    else:
        return
    if (np.subtract(b, a) @ axis) * sign < 0:
        a, b = b, a
    along = b - centre
    length = np.linalg.norm(along)
    if length < 3 * width or abs(along @ axis) < 0.98 * length:
        return
    along /= length
    start = centre + along * width / 2
    first = _section(start, along, width)
    mouth = shapely.get_coordinates(route_area(walk, width).intersection(ray))
    if len(mouth) != 2:
        return
    landing = _panel(
        _strip(mouth, first), [mouth, first], z, material, start, np.zeros(2), first
    )
    for reach in np.arange(min(length - width / 2, 5 * width), 2 * width, -width / 2):
        last = _section(centre + along * reach, along, width)
        levels = height(np.linspace(*last, 33))
        if not np.isfinite(levels).all():
            return
        target = (levels.max() + levels.min()) / 2
        count = int(np.ceil((z - target) / 0.2))
        if count < 2 or count > GROUND_FLIGHT_LIMIT:
            continue
        end = start + along * (0.06 + 0.27 * (count - 1))
        rest = _section(end + GROUND_LANDING_M * along, along, width)
        if (last[0] - rest[0]) @ along < width / 2:
            continue
        link = shapely.LineString([start, end])
        stair = fit_counted_stairway(link, width, (z, target), count, material)
        if stair is None:
            continue
        port = stair.ports[-1].edge
        bottom = _panel(
            _strip(port, rest), [port, rest], target, material, end, np.zeros(2), port
        )
        return (
            stair,
            (landing, bottom, _exit(rest, last, target, material, along, height)),
            link,
        ), mouth


def _walk(
    walk, spurs, width, table, limits, axis, normal, span, material, pavement, height
):
    node = table.start
    y = span / 2
    flights = []
    pieces = []
    for mark, sign, spur in zip(limits, (-1, 1), spurs, strict=True):
        plane = shapely.LineString(
            [node + mark * axis, node + mark * axis + normal * 12]
        )
        hit = pavement.intersection(plane)
        if hit.geom_type != "LineString" or hit.is_empty:
            return
        kerb = np.array(hit.coords[-1])
        z = table.heights(kerb[None])[0]
        step = _stairs(walk, node, axis, normal, mark, z, sign, width, material, height)
        if not step:
            return
        flight, mouth = step
        flights.append(flight)
        boundary = shapely.LineString([node + normal * y, kerb])
        box = _strip(
            np.array([node, node + normal * 12]),
            np.array([node + axis * mark, node + axis * mark + normal * 12]),
        )
        base = route_area(walk, width).intersection(box)
        connection = route_area(spur, width).intersection(box)
        area = base.union(connection).difference(pavement)
        if area.geom_type != "Polygon" or area.is_empty:
            return
        edge = shapely.LineString([node, node + normal * 12])
        slope = ((kerb - node - normal * y) @ table.gradient) / mark
        panel = _panel(area, [edge, boundary, mouth], z, material, kerb, axis * slope)
        # Carry the bank through the verge. Leaving native ground between
        # two elevated pavements would enclose a trench at the crossings.
        for gap in shapely.get_parts(
            box.difference(pavement, grid_size=1e-6).difference(area, grid_size=1e-6)
        ):
            if gap.area < 1e-5 or not gap.dwithin(boundary, 1e-6):
                continue
            if (
                gap.geom_type != "Polygon"
                or gap.interiors
                or not gap.dwithin(base, 1e-6)
            ):
                return
            rim = gap.boundary.difference(
                shapely.union_all([boundary, edge, area]).buffer(4e-6)
            )
            pieces.append(replace(panel, footprint=gap, rim=rim, material="ground"))
            panel = replace(panel, rim=panel.rim.difference(gap.buffer(4e-6)))
        pieces.append(panel)
    return flights, pieces


def _through(routes, node):
    arms = []
    for geom, tags in routes:
        if (
            tags.get("class") != "minor"
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or tags.get("brunnel")
        ):
            continue
        for part in shapely.get_parts(geom):
            if part.geom_type != "LineString" or not part.dwithin(
                shapely.Point(node), 1e-6
            ):
                continue
            for i, j in ((0, 1), (-1, -2)):
                if np.linalg.norm(part.coords[i] - node) < 1e-6:
                    delta = part.coords[j] - node
                    if np.linalg.norm(delta) < 1e-6:
                        return
                    arms.append((delta, at_grade_width(tags)))
    if len(arms) != 2 or not arms[0][1] or arms[0][1] != arms[1][1]:
        return
    a, b = [v / np.linalg.norm(v) for v, _ in arms]
    if a @ b > -0.999:
        return
    return arms


def _cut(point, normal, width, pavement):
    ray = shapely.LineString([point - width * normal, point + width * normal])
    part = ray.intersection(pavement)
    if part.geom_type != "LineString" or abs(part.length - width) > 0.01:
        return
    return np.array(part.coords)[[0, -1]]


def _transition(first, last, direction, plane, height):
    mid = first.mean(axis=0)
    across = first[1] - first[0]
    gradient = plane.gradient @ across / (across @ across) * across
    level = plane.heights(mid[None])[0]
    return KerbApproach(
        _strip(first, last),
        shapely.LineString(),
        level,
        0,
        "road",
        mid,
        gradient,
        shapely.MultiLineString([[a, b] for a, b in zip(first, last, strict=True)]),
        direction,
        direction,
        last,
        height,
    )


def _arm(first, delta, width, plane, pavement, height):
    direction = delta / np.linalg.norm(delta)
    # Measure each strip from the actual table edge, which may be skew
    # to this arm. Meet the receiving road on its own transverse section.
    across = first[1] - first[0]
    normal = across[::-1] * [1, -1] / np.linalg.norm(across)
    lateral = direction[::-1] * [1, -1]
    if lateral @ across < 0:
        lateral = -lateral
    centre = first.mean(axis=0)
    for reach in np.arange(
        width,
        np.linalg.norm(delta) - np.linalg.norm(centre - plane.start) - width / 2,
        width / 4,
    ):
        last = _cut(centre + reach * direction, lateral, width, pavement)
        if last is None:
            return
        panel = _transition(first, last, direction, plane, height)
        panel = replace(panel, normal=normal)
        if not pavement.boundary.buffer(3e-6).covers(panel.rim):
            return
        if _grades(panel, 0.9 * GRADE_LIMITS["minor"]):
            return panel


def _table(
    node, arms, approach, near, far, limits, axis, normal, width, pavement, height
):
    start, end = limits
    a = _cut(node + start * axis, normal, width, pavement)
    b = _cut(node + end * axis, normal, width, pavement)
    if a is None or b is None:
        return
    # Extend each side independently until the two kerbs diverge.
    first = np.array([line.coords[0] for line in approach.rim.geoms])
    direction = approach.direction
    mouth = []
    for pt in first:
        line = shapely.LineString([pt, pt + direction * (approach.reach + width / 2)])
        gap = line.difference(pavement.boundary.buffer(1e-7))
        if gap.is_empty:
            return
        mouth.append(pt + direction * gap.distance(shapely.Point(pt)))
    mouth = np.asarray(mouth)
    if (mouth[0] - mouth[1]) @ axis > 0:
        first = first[::-1]
        mouth = mouth[::-1]
    area = shapely.Polygon([a[0], *mouth, b[0], b[1], node + normal * width / 2, a[1]])
    if not area.is_valid or np.min((mouth - first) @ direction) < approach.reach - 1e-5:
        return
    p = near.rim
    q = far.lip[[0, -1]].mean(axis=0)
    if (q - p) @ axis < width or (p - node) @ axis >= 0 or (q - node) @ axis <= 0:
        return
    # Follow the fall of the bank while reserving some grade for the
    # skew of the footways. Keep the first landing and second kerb fixed.
    z = height(node + np.array([-normal, normal]) * width / 2)
    if not np.isfinite(z).all() or z[0] - z[1] <= MAXIMUM_GRADE * width:
        return
    crossfall = -0.95 * MAXIMUM_GRADE
    slope = (height(q[None])[0] - near.elevation - crossfall * ((q - p) @ normal)) / (
        (q - p) @ axis
    )
    if not np.isfinite(slope) or abs(slope) > MAXIMUM_GRADE:
        return
    gradient = slope * axis + crossfall * normal
    level = near.elevation + (node - p) @ gradient
    cuts = [a, b, mouth, shapely.get_coordinates(near.footprint)[2:4], far.lip]
    table = _panel(area, cuts, level, "road", node, gradient)
    side = _transition(first, mouth, direction, approach, table.heights)
    if not _grades(side, GRADE_LIMITS["service"]):
        return
    before = _arm(a, arms[0][0], width, table, pavement, height)
    after = _arm(b, arms[1][0], width, table, pavement, height)
    if before and after:
        return table, side, before, after


def _grades(panel, limit):
    # Interpolate from the full opening to the actual kerb.
    end = shapely.get_coordinates(shapely.LineString(panel.lip).segmentize(0.1))
    run = ((end - panel.start) @ panel.normal) / (panel.direction @ panel.normal)
    if run.min() <= 0:
        return False
    start = end - run[:, None] * panel.direction
    z = panel.elevation + (start - panel.start) @ panel.gradient
    return np.all(abs(panel.terrain(end) - z) <= limit * run + 1e-6)


@dataclass(frozen=True)
class JunctionPanel(WalkPanel):
    axis: np.ndarray
    stations: np.ndarray
    lift: float

    def heights(self, ground):
        offsets = np.interp(ground[:, :2] @ self.axis, self.stations, [0, self.lift, 0])
        return super().heights(ground) + offsets

    @property
    def breaks(self):
        normal = self.axis[::-1] * [1, -1]
        cross = shapely.get_coordinates(self.footprint) @ normal
        ends = np.array([cross.min() - 1, cross.max() + 1])[:, None] * normal
        for station in self.stations:
            cut = shapely.LineString(ends + station * self.axis)
            yield from shapely.get_parts(self.footprint.intersection(cut))


def _turn_grade(side):
    # A turning wheel can follow the steepest descent. Bound both components
    # together at the four corners of the linearly interpolated strips.
    run = (side.lip - side.start) @ side.direction
    first = side.lip - run[:, None] * side.direction
    width = np.linalg.norm(first[1] - first[0])
    end = side.terrain(side.lip)
    along = (end - side.heights(first)) / run
    across = (end[1] - end[0] - along * (run[1] - run[0])) / width
    return np.hypot(along, np.maximum(abs(across), np.linalg.norm(side.gradient))).max()


def _turn(table, side, pieces, axis, near, far, ends, width):
    limit = GRADE_LIMITS["service"]
    if _turn_grade(side) <= limit:
        return table, side, pieces

    # Raise the mouth towards its downhill corner, tapering to zero before
    # either crossing. Carry the same profile through the verge and walk.
    left = max(
        (shapely.get_coordinates(near.footprint) @ axis).max(),
        ends[0] @ axis + width / 2,
    )
    right = min(
        (shapely.get_coordinates(far.footprint) @ axis).min(),
        ends[1] @ axis - width / 2,
    )
    lip = side.lip @ axis
    if not left < lip.min() or not lip.max() < right:
        return
    peak = lip.max() if table.gradient @ axis < 0 else lip.min()
    stations = np.array([left, peak, right])
    slopes = np.array([p.gradient @ axis for p in [table, *pieces]])
    budget = 0.95 * MAXIMUM_GRADE
    capacity = min(
        (budget - slopes.max()) * (peak - left),
        (budget + slopes.min()) * (right - peak),
    )
    if capacity <= 0:
        return

    def profile(panel, rise):
        return JunctionPanel(**vars(panel), axis=axis, stations=stations, lift=rise)

    for rise in capacity * np.arange(1, 11) / 10:
        raised = profile(table, rise)
        approach = replace(side, terrain=raised.heights)
        if _turn_grade(approach) <= limit:
            return raised, approach, [profile(p, rise) for p in pieces]


def fit_junction(branch, flights, added, road, spur, paths, routes, pavement, height):
    near = branch[1][0]
    far = next((p for p in flights[-2][1] if isinstance(p, KerbApproach)), None)
    if far is None:
        return
    approach = min(
        added[-2:],
        key=lambda p: np.linalg.norm(p.start + p.reach * p.direction - far.start),
    )
    tail = approach.start + approach.reach * approach.direction
    node = min(np.array(road.coords), key=lambda p: np.linalg.norm(p - tail))
    arms = _through(routes, node)
    if not arms:
        return
    width = arms[0][1]
    arms.sort(key=lambda arm: (far.start - near.rim) @ arm[0])
    axis = arms[1][0] / np.linalg.norm(arms[1][0])
    normal = axis[::-1] * [1, -1]
    if normal @ approach.direction < 0:
        normal = -normal
    if (
        normal @ near.direction < 0.99
        or normal @ far.direction < 0.98
        or normal @ approach.direction < 0.95
    ):
        return
    w = near.edge.length
    connections = list(_connections(paths, near, spur, w))
    if len(connections) != 1:
        return
    crossing, walk, ends = connections[0]
    limits = (ends - node) @ axis + np.array([-0.9, 0.9]) * w
    if limits[0] >= -w or limits[1] <= w:
        return
    result = _table(
        node, arms, approach, near, far, limits, axis, normal, width, pavement, height
    )
    if not result:
        return
    table, side, before, after = result
    walkway = _walk(
        walk,
        [crossing, spur],
        w,
        table,
        limits,
        axis,
        normal,
        width,
        near.material,
        pavement,
        height,
    )
    if walkway is None:
        return
    stairs, pieces = walkway
    table = replace(
        table,
        rim=table.rim.difference(
            shapely.union_all([p.footprint for p in pieces]).buffer(5e-6)
        ),
    )
    turn = _turn(table, side, pieces, axis, near, far, ends, w)
    if turn is None:
        return
    table, side, pieces = turn
    edge = shapely.get_coordinates(near.edge)
    lip = edge + near.direction * near.reach
    entry = KerbApproach(
        near.footprint,
        near.edge,
        near.elevation,
        near.reach,
        near.material,
        edge.mean(axis=0),
        np.zeros(2),
        shapely.MultiLineString([[a, b] for a, b in zip(edge, lip, strict=True)]),
        near.direction,
        near.direction,
        lip,
        table.heights,
    )
    ramp = replace(far, terrain=table.heights)
    if not _grades(entry, MAXIMUM_GRADE) or not _grades(ramp, MAXIMUM_GRADE):
        return

    # Only the two aprons change. Keep their other ends seated at the
    # original stair and walking heights.
    def update(access):
        flight, panels, axis = access
        adjusted = tuple(
            entry if p is near else ramp if p is far else p for p in panels
        )
        return flight, adjusted, axis

    new = [p for p in added if p is not approach]
    return (
        update(branch),
        list(map(update, flights)),
        new,
        stairs,
        [table, side, before, after, *pieces],
        (crossing, walk, spur),
    )


def terminal_descent(access, walk, width, height, paths, pavement):
    """Continue past a level bend when a steep last leg leads to a free end."""
    stair, panels, axis = access
    apron = panels[-1]
    origin = apron.edge.centroid
    if not walk.dwithin(origin, 1e-6):
        return
    station = walk.project(origin)
    for end in (0, walk.length):
        tail = substring(walk, station, end)
        points = np.asarray(tail.coords)
        if len(points) < 3 or (points[1] - points[0]) @ apron.direction <= 0:
            continue
        delta = points[-1] - points[-2]
        run = np.linalg.norm(delta)
        if run <= 2 * GROUND_LANDING_M:
            continue
        along = delta / run
        start = points[-2] + GROUND_LANDING_M * along
        stop = points[-1] - GROUND_LANDING_M * along
        last = _section(points[-1], along, width)
        # A flat-ended path can touch this edge without overlapping the
        # landing. Such a connection needs a shared height at the seam.
        edge = shapely.LineString(last)
        if edge.dwithin(pavement, 1e-6) or any(
            line is not walk and line.dwithin(edge, w / 2 + 1e-6)
            for line, _, w in paths
        ):
            continue
        bottom = _section(stop, along, width)
        z = height(np.vstack([bottom, last]))
        if not np.isfinite(z).all():
            continue
        level = (z.min() + z.max()) / 2
        if apron.elevation - level <= MAXIMUM_GRADE * run:
            continue
        link = shapely.LineString([start, stop])
        flight = fit_stairway_with_rest(
            link,
            width,
            apron.elevation,
            level,
            apron.material,
            rest_depth=GROUND_LANDING_M,
            max_risers=GROUND_FLIGHT_LIMIT,
        )
        if flight is None:
            continue
        first = _section(start, along, width)
        turn = route_area(shapely.LineString([*points[:-1], start]), width)
        entry = shapely.get_coordinates(apron.edge)
        if turn.geom_type != "Polygon" or turn.interiors:
            continue
        if not turn.boundary.buffer(1e-6).covers(
            shapely.MultiLineString([entry, first])
        ):
            continue
        corner = _panel(
            turn,
            [entry, first],
            apron.elevation,
            apron.material,
            points[0],
            np.zeros(2),
            first,
        )
        landing = _panel(
            _strip(bottom, last),
            [bottom],
            level,
            apron.material,
            stop,
            np.zeros(2),
            bottom,
        )
        return (stair, panels[:-1], axis), (flight, (corner, landing), link)
