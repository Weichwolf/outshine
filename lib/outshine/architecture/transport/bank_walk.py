"""Grade the receiving walk from a stair bend past a side crossing."""

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.terrain.ground_surface import PASSAGE_WIDTH_M, path_material, route_area

from .passage_pavement import MAXIMUM_GRADE
from .stair_continuations import ExitApron, _eligible
from .stair_walk_profile import WalkPanel
from .stairs import GROUND_FLIGHT_LIMIT, fit_counted_stairway

# Bound earthworks independently of the surface grade.
MAX_RETAINED_M = 3.0


def _section(point, along, width):
    side = along[::-1] * [1, -1] * (width / 2)
    return np.array([point + side, point - side])


def _strip(a, b):
    if (a[0] - a[1]) @ (b[0] - b[1]) < 0:
        b = b[::-1]
    return shapely.Polygon([*a, *b[::-1]])


def _panel(
    area, cuts, level, material, origin, gradient, port=None, *, panel_type=WalkPanel
):
    rim = area.boundary.difference(shapely.MultiLineString(cuts).buffer(3e-6))
    return panel_type(
        area,
        port if isinstance(port, shapely.Geometry) else shapely.LineString(port),
        level,
        0,
        material,
        origin,
        gradient,
        rim,
    )


class CrossingExit(ExitApron):
    @property
    def breaks(self):
        # Keep the centreline grade separate from the steep outside
        # corners of the native transverse section.
        return (shapely.LineString([self.edge.centroid.coords[0], self.rim]),)


def replacement_area(pieces, walk, accesses, domain, blockers, paths, used):
    """Require a single free footprint covering the existing exit."""
    area = shapely.union_all(pieces, grid_size=1e-6)
    occupied = [
        *blockers,
        *(f.footprint for f, _, _ in accesses),
        *(p.footprint for _, panels, _ in accesses for p in panels if p is not walk),
    ]
    if (
        area.geom_type != "Polygon"
        or area.interiors
        or area.area < sum(p.area for p in pieces) - 1e-5
        or area.difference(domain).area > 1e-5
        or walk.footprint.difference(area).area > 1e-5
        or any(
            area.intersects(b) and area.intersection(b).area > 1e-5 for b in occupied
        )
        or any(
            g not in used
            and g.dwithin(area, w / 2)
            and area.intersection(route_area(g, w)).area > 1e-5
            for g, _, w in paths
        )
    ):
        return
    return area


def _exit(a, b, level, material, direction, height):
    return CrossingExit(
        _strip(a, b),
        shapely.LineString(a),
        level,
        np.linalg.norm(b.mean(axis=0) - a.mean(axis=0)),
        material,
        b.mean(axis=0),
        direction,
        height,
    )


@dataclass(frozen=True)
class KerbApproach(WalkPanel):
    direction: np.ndarray
    normal: np.ndarray
    lip: np.ndarray
    terrain: Callable

    def heights(self, ground):
        # Measure each longitudinal strip to its own point on the skew kerb.
        points = ground[:, :2]
        normal = self.normal
        run = ((points - self.start) @ normal) / (self.direction @ normal)
        first = points - run[:, None] * self.direction
        side = self.direction[::-1] * [1, -1]
        x = (self.lip - self.start) @ side
        order = np.argsort(x)
        depth = ((self.lip - self.start) @ normal) / (self.direction @ normal)
        length = np.interp((first - self.start) @ side, x[order], depth[order])
        end = first + length[:, None] * self.direction
        z = self.elevation + (first - self.start) @ self.gradient
        return z + run / length * (self.terrain(end) - z)


def _branch(spur, across, width, pavement):
    a, b = np.asarray(spur.coords)
    if (b - a) @ across < 0:
        a, b = b, a
    if spur.length < width:
        return
    direction = (b - a) / spur.length
    if direction @ across < 0.98:
        return
    start = _section(a, direction, width)
    lip = []
    for point in start:
        ray = shapely.LineString([point, point + b - a])
        hits = shapely.get_coordinates(ray.intersection(pavement.boundary))
        if not len(hits):
            return
        lip.append(hits[np.argmin(np.linalg.norm(hits - point, axis=1))])
    lip = np.asarray(lip)
    kerb = pavement.boundary.intersection(_strip(start, start + b - a))
    for line in shapely.get_parts(shapely.line_merge(kerb)):
        if line.buffer(2e-6).covers(shapely.MultiPoint(lip)):
            lip = np.array(line.coords)
            # A hooked kerb can intersect one strip more than once.
            x = lip @ (direction[::-1] * [1, -1])
            if np.ptp(x) > width + 1e-6 or np.abs(np.diff(x)).sum() > width + 1e-6:
                return
            return direction, lip


def _fork(opening, branch, across, level, gradient, material, height):
    direction, lip = branch
    return KerbApproach(
        shapely.Polygon([*opening, *lip[::-1]]),
        shapely.LineString(),
        level,
        0,
        material,
        opening[0],
        gradient,
        shapely.MultiLineString(
            [[a, b] for a, b in zip(opening, lip[[0, -1]], strict=True)]
        ),
        direction,
        across,
        lip,
        height,
    )


def _apron(stair, link, turn, edge, along, across, width, branch, height):
    direction, lip = branch
    start = edge.mean(axis=0)
    samples = shapely.get_coordinates(shapely.LineString(lip).segmentize(width / 32))
    run = ((samples - start) @ across - width / 2) / (direction @ across)
    mouth = samples - run[:, None] * direction
    x = (mouth - start) @ along
    z = height(samples)
    if x.min() <= 0 or run.min() <= 0 or not np.isfinite(z).all():
        return
    # Share the kerb's transverse grade between the through walk and
    # the side approach. Reserve enough fall for every strip of the ramp.
    slope = np.clip((z[-1] - z[0]) / (x[-1] - x[0]), -MAXIMUM_GRADE, MAXIMUM_GRADE)
    rise = z - slope * x
    low = np.max(rise - MAXIMUM_GRADE * run)
    high = np.min(rise + MAXIMUM_GRADE * run)
    top = stair.ports[0].elevation
    capacity = min(GROUND_FLIGHT_LIMIT, int((link.length - 0.05) / 0.27) + 1)
    count = max(2, int(np.ceil((top - high) / 0.2)))
    if count > capacity or low > high:
        return
    low = max(low, top - 0.2 * count)
    high = min(high, top - 0.1 * count)
    if low > high:
        return
    level = (low + high) / 2
    flight = fit_counted_stairway(link, width, (top, level), count, stair.material)
    if flight is None:
        return
    opening = mouth[[0, -1]]
    end = start + x.max() * along
    cut = _section(end, along, width)
    walk = _panel(
        _strip(edge, cut),
        [edge, cut, opening],
        level,
        turn.material,
        start,
        slope * along,
    )
    fork = _fork(
        opening,
        branch,
        across,
        level + slope * x[0],
        slope * along,
        turn.material,
        height,
    )
    return (
        flight,
        (replace(turn, elevation=level), walk, fork),
        cut,
        level + slope * x.max(),
    )


def _corridor(a, b, along, across, width, occupied):
    area = _strip(a, b)
    axis = shapely.LineString([a.mean(axis=0), b.mean(axis=0)])
    for block in occupied:
        if not block.intersects(area) or area.intersection(block).area <= 1e-8:
            continue
        # Keep the central passage and compensate for a clipped corner
        # by widening the opposite verge over the affected stations.
        if block.distance(axis) <= PASSAGE_WIDTH_M / 2:
            return
        points = shapely.get_coordinates(area.intersection(block)) - a.mean(axis=0)
        if not len(points):
            return
        x, y = points @ along, points @ across
        if y.min() <= 0 <= y.max() or x.min() < width or x.max() > axis.length - width:
            return
        offset = -np.sign(y.mean()) * across
        base = a.mean(axis=0) + width / 2 * offset
        shift = width / 2 - np.min(abs(y))
        extension = shapely.Polygon(
            [
                base + (x.min() - width) * along,
                base + x.min() * along + shift * offset,
                base + x.max() * along + shift * offset,
                base + (x.max() + width) * along,
            ]
        )
        area = area.union(extension, grid_size=1e-6).difference(block, grid_size=1e-6)
        if area.geom_type != "Polygon" or area.interiors:
            return
    return area


def _corner(
    cut, level, bend, end, tip, along, across, width, material, height, occupied, branch
):
    direction, lip = branch
    run = ((lip - bend) @ across - width / 2) / (direction @ across)
    opening = (lip - run[:, None] * direction)[[0, -1]]
    if run.min() <= 0:
        return
    z = height(lip)
    target = (z.min() + z.max()) / 2
    if not np.isfinite(z).all() or np.max(abs(z - target) / run) > MAXIMUM_GRADE:
        return
    fork = _fork(opening, branch, across, target, np.zeros(2), material, height)
    last = _section(
        bend + (np.min((opening - bend) @ along) - width / 2) * along, along, width
    )
    length = (last.mean(axis=0) - cut.mean(axis=0)) @ along
    if length <= width or abs(target - level) > length * MAXIMUM_GRADE:
        return
    area = _corridor(cut, last, along, across, width, occupied)
    if area is None:
        return
    road_walk = _panel(
        area,
        [cut, last],
        level,
        material,
        cut.mean(axis=0),
        along * ((target - level) / length),
    )
    if np.linalg.norm(tip - end) < 3 * width:
        return
    uphill = (tip - end) / np.linalg.norm(tip - end)
    start = end + uphill * width / 2
    first = _section(start, uphill, width)
    corner = route_area(
        shapely.LineString([last.mean(axis=0), bend, end, start]), width
    )
    cuts = [last, first, opening]
    if not corner.boundary.buffer(3e-6).covers(shapely.MultiLineString(cuts)):
        return
    lower = _panel(corner, cuts, target, material, bend, np.zeros(2), first)
    for reach in np.arange(2 * width, 3 * width, width / 4):
        far = _section(end + reach * uphill, uphill, width)
        levels = height(np.linspace(*far, 33))
        if not np.isfinite(levels).all():
            return
        top = (levels.min() + levels.max()) / 2
        count = int(np.ceil((top - target) / 0.20))
        if count < 2 or count > GROUND_FLIGHT_LIMIT:
            continue
        finish = start + ((count - 1) * 0.27 + 0.06) * uphill
        axis = shapely.LineString([start, finish])
        rest = _section(finish + width / 2 * uphill, uphill, width)
        distance = (far[0] - rest[0]) @ uphill
        if distance < width / 4 or np.ptp(levels) / 2 > MAXIMUM_GRADE * distance:
            continue
        stair = fit_counted_stairway(axis, width, (target, top), count, material)
        if stair is None:
            continue
        port = stair.ports[-1].edge
        landing = _panel(
            _strip(port, rest), [port, rest], top, material, finish, np.zeros(2), port
        )
        yield (
            stair,
            (
                road_walk,
                fork,
                lower,
                landing,
                _exit(rest, far, top, material, uphill, height),
            ),
            axis,
        )


def receiving_walk(descent, used, paths, width, pavement, height, occupied):
    stair, (turn, exit_panel), link = descent
    _, _, far, walk = used
    if len(walk.coords) != 3:
        return
    pts = np.array(walk.coords)
    if np.linalg.norm(pts[0] - exit_panel.rim) > np.linalg.norm(
        pts[-1] - exit_panel.rim
    ):
        pts = pts[::-1]
    start, bend, end = pts
    along = exit_panel.direction
    if np.linalg.norm(start - exit_panel.rim) > width:
        return
    edge = np.array(exit_panel.edge.coords)
    for i, j in [(0, 1), (-1, -2)]:
        if np.linalg.norm(far.coords[i] - end) < 1e-6:
            tip = np.array(far.coords[j])
            break
    else:
        return
    candidates = [
        spur
        for spur, tags, w in paths
        if spur not in used
        and w == width
        and _eligible(tags)
        and len(spur.coords) == 2
        and path_material(tags) == turn.material
    ]
    for spur in candidates:
        ends = np.array(spur.coords)
        node = ends[np.argmin(np.linalg.norm(ends - start, axis=1))]
        if (
            np.linalg.norm(node - start) > 3 * width
            or walk.distance(shapely.Point(node)) > width / 2
        ):
            continue
        across = along[::-1] * [1, -1]
        if (ends.mean(axis=0) - start) @ across < 0:
            across = -across
        branch = _branch(spur, across, width, pavement)
        if branch is None:
            continue
        result = _apron(stair, link, turn, edge, along, across, width, branch, height)
        if not result:
            continue
        flight, panels, cut, level = result
        for other in candidates:
            if other is spur or other.distance(shapely.Point(bend)) > 2 * width:
                continue
            next_branch = _branch(other, across, width, pavement)
            if next_branch is None:
                continue
            for climb in _corner(
                cut,
                level,
                bend,
                end,
                tip,
                along,
                across,
                width,
                turn.material,
                height,
                occupied,
                next_branch,
            ):
                yield [(flight, panels, link), climb], (spur, other)
