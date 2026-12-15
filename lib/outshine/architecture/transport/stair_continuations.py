"""Continue a steep pedestrian approach from a fitted stair to gentler ground."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import at_grade_width, path_material

from .route_class import NON_PUBLIC
from .stair_branches import StairApron
from .stair_walk_profile import grade_side_walk, landing_sections
from .stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    _longest_flight,
    fit_stairway_with_rest,
    stairway_from_treads,
)

_MAX_GRADE = 0.12
_SAMPLE_M = 0.25


def _eligible(tags):
    return (
        tags.get("subclass") in {"footway", "pedestrian"}
        and tags.get("access") not in NON_PUBLIC
        and tags.get("foot") not in NON_PUBLIC
        and tags.get("footway") != "crossing"
        and tags.get("wheelchair") not in {"yes", "designated"}
        and tags.get("bicycle") != "designated"
    )


def _walks(features, ports, replaced, domain):
    ends = defaultdict(list)
    lines = []
    widths = []
    for name, geom, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") == "steps"
        ):
            continue
        width = at_grade_width(tags)
        if width is None:
            continue
        parts = shapely.get_parts(geom)
        for line in parts[shapely.intersects(parts, domain)]:
            if line.geom_type != "LineString" or line.is_empty:
                continue
            index = len(lines)
            lines.append(line)
            widths.append(width)
            if not _eligible(tags) or shapely.normalize(line) in replaced:
                continue
            for end in (0, -1):
                point = line.coords[end]
                other = line.coords[1 if end == 0 else -2]
                ends[point].append((index, other, width, path_material(tags)))
    tree = shapely.STRtree(lines)
    for point, port in ports.items():
        if len(ends[point]) != 1:
            continue
        [(index, _, width, material)] = ends[point]
        line = lines[index]
        if line.coords[-1] == point:
            line = line.reverse()
        yield port, line, width, material, ends, tree, widths, index


def _exits(line, port, width, height, domain):
    # Stop at the first sustained easing of the slope. The last landing
    # and the blend to the walk must lie on one straight leg.
    length = min(line.length, domain.length / 2)
    stations = np.arange(0, length, _SAMPLE_M)
    if len(stations) < 2:
        return
    points = shapely.line_interpolate_point(line, stations)
    inside = shapely.covers(domain, points)
    if not inside.all():
        stations = stations[: np.argmin(inside)]
    xy = shapely.get_coordinates(points[: len(stations)])
    if len(xy) < 2:
        return
    z = height(xy)
    grades = np.diff(z) / _SAMPLE_M
    sign = np.sign(z[1] - port.elevation)
    if sign * grades[0] <= _MAX_GRADE:
        return
    for i, stop in enumerate(stations[1:], 1):
        if sign * (z[i] - port.elevation) < _MAX_GRADE * stop:
            return
        if stop < 3 * GROUND_LANDING_M:
            continue
        a = i - round(GROUND_LANDING_M / _SAMPLE_M)
        direction = (xy[i] - xy[a]) / GROUND_LANDING_M
        side = direction[::-1] * [1, -1] * (width / 2)
        edge = np.round([xy[i] + side, xy[i] - side], 6)
        for reach in (width / 2, width):
            b = i + int(np.ceil(reach / _SAMPLE_M))
            if b >= len(stations) or np.max(abs(grades[a:b])) > _MAX_GRADE:
                break
            if np.linalg.norm(xy[b] - xy[a]) < stations[b] - stations[a] - 1e-6:
                break
            rim = edge + reach * direction
            if not np.all(shapely.covers(domain, shapely.points(rim))):
                break
            levels = height(rim)
            # Leave enough length to absorb the crossfall on the far edge.
            if np.ptp(levels) / 2 <= reach * _MAX_GRADE:
                yield stop, xy[i], direction, edge, rim, float(np.mean(levels)), reach
                break


@dataclass(frozen=True)
class ExitApron(StairApron):
    rim: np.ndarray
    direction: np.ndarray
    terrain: Callable

    def heights(self, ground):
        xy = ground[:, :2]
        near = shapely.distance(self.edge, shapely.points(xy))
        far = np.maximum(0, (self.rim - xy) @ self.direction)
        z = self.terrain(xy + far[:, None] * self.direction)
        return self.elevation + near / (near + far) * (z - self.elevation)


def _side_exit(stair, node, arm, height, domain):
    _, end, width, material = arm
    direction = np.subtract(end, node)
    length = np.linalg.norm(direction)
    if length < 2 * width:
        return None
    direction /= length
    side = direction[::-1] * [1, -1] * (width / 2)
    start = np.array([node + side, node - side])
    rim = start + direction * 2 * width
    area = shapely.Polygon(np.vstack((start, rim[::-1]))).difference(
        stair.footprint, grid_size=1e-6
    )
    if area.geom_type != "Polygon" or area.is_empty or not domain.covers(area):
        return None
    contact = area.boundary.intersection(stair.footprint.boundary, grid_size=1e-6)
    if contact.length < width - 1e-5:
        return None
    z = stair.heights[-1]
    if (
        not shapely.union_all(stair.treads[stair.heights == z])
        .buffer(2e-6)
        .covers(contact)
    ):
        return None
    run = shapely.LineString(rim).distance(contact)
    if run < width / 2 or max(abs(height(rim) - z)) > _MAX_GRADE * run:
        return None
    return ExitApron(
        area, contact, z, run, material, rim.mean(axis=0), direction, height
    )


def _entry_sections(port, next_edge, width):
    # Keep the outside of a skew landing wide enough to finish the
    # incoming stride before turning. Do not pinch the inside of the bend.
    edge = port.edge[::-1]
    across = edge[0] - edge[1]
    across /= np.linalg.norm(across)
    outward = across[::-1] * [-1, 1]
    delta = next_edge - edge
    inward = (delta @ across) * [-1, 1]
    if not np.any(inward > 1e-6):
        return edge[None]
    reach = np.minimum(width / 2, (delta @ outward) * 0.75)
    corner = (edge + next_edge) / 2
    turn = inward > 1e-6
    corner[turn] = edge[turn] + reach[turn, None] * outward
    return np.stack((edge, corner))


def _continuation(port, line, width, material, ends, height, domain):
    first = np.subtract(line.coords[1], port.point)
    length = np.linalg.norm(first)
    if length <= GROUND_LANDING_M:
        return
    first /= length
    edge = port.edge[1] - port.edge[0]
    if first @ (edge[::-1] * [-1, 1]) <= 0:
        return
    start = GROUND_LANDING_M + np.max(abs((port.edge - port.point) @ first))
    if start >= length:
        return
    for stop, target, direction, exit_edge, rim, level, reach in _exits(
        line, port, width, height, domain
    ):
        # A transverse path must open on a level landing. Bring the
        # landing back past its full width before distributing the rises.
        forks = [
            (point, arm)
            for point in line.coords[1:-1]
            if point in ends and line.project(shapely.Point(point)) < stop
            for arm in ends[point]
        ]
        finish = stop - GROUND_LANDING_M
        for point, arm in forks:
            finish = min(
                finish,
                line.project(shapely.Point(point)) - GROUND_LANDING_M - arm[2] / 2,
            )
        if finish <= start:
            continue
        landing = landing_sections(substring(line, finish, stop), width)
        if landing is None:
            continue
        middle = substring(line, start, finish)
        flight = fit_stairway_with_rest(
            middle,
            width,
            port.elevation,
            level,
            material,
            rest_depth=GROUND_LANDING_M,
            max_risers=GROUND_FLIGHT_LIMIT,
        )
        if flight is None:
            continue
        # Preserve the skew of the existing port and reserve a level tread
        # on both sides of the new flight, including its narrow edge.
        entry = _entry_sections(port, flight.sections[0], width)
        sections = np.vstack((entry, flight.sections, landing[1:]))
        corners = np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
        stair = stairway_from_treads(
            np.array([port.point, target]),
            corners,
            np.r_[
                np.full(len(entry), port.elevation),
                flight.heights,
                np.full(len(landing) - 1, level),
            ],
            material,
        )
        if stair is None or _longest_flight(stair) > GROUND_FLIGHT_LIMIT:
            continue
        apron = ExitApron(
            shapely.Polygon(np.vstack((exit_edge, rim[::-1]))),
            shapely.LineString(exit_edge),
            level,
            reach,
            material,
            rim.mean(axis=0),
            direction,
            height,
        )
        sides = [_side_exit(stair, point, arm, height, domain) for point, arm in forks]
        if all(sides):
            yield (
                stair,
                (apron, *sides),
                substring(line, 0, stop),
                forks,
            )


def stair_continuations(features, stairs, domain, blockers, joined, replaced, height):
    ports = {p.point: p for stair in stairs for p in stair.ports}
    obstacles = shapely.STRtree(shapely.get_parts(blockers))
    occupied = shapely.Polygon()
    for port, line, width, material, ends, tree, widths, index in _walks(
        features, ports, replaced, domain
    ):
        edge = shapely.LineString(port.edge)
        if joined.intersection(edge, grid_size=1e-6).length > 1e-6:
            continue
        for stair, aprons, axis, forks in _continuation(
            port, line, width, material, ends, height, domain
        ):
            branches = {arm[0] for _, arm in forks}
            parts = [stair.footprint, *(a.footprint for a in aprons)]
            area = shapely.union_all(parts, grid_size=1e-6)
            if area.area < sum(part.area for part in parts) - 1e-5:
                continue
            if not domain.covers(area) or occupied.intersects(area):
                break
            # Do not cut an unrelated route crossing the new flight.
            if set(tree.query(area, "intersects")) - branches - {index}:
                break
            nearby = obstacles.geometries[obstacles.query(area)]
            if np.any(shapely.area(shapely.intersection(nearby, area)) > 1e-6):
                break
            exits = [aprons[0]]
            for (point, (branch, _, span, _)), side in zip(
                forks, aprons[1:], strict=True
            ):
                walk = tree.geometries[branch]
                if walk.coords[0] != point:
                    walk = walk.reverse()
                panels = ()
                if domain.covers(walk):
                    panels = grade_side_walk(walk, span, stair, side, height, domain)
                if panels:
                    strip = shapely.union_all(
                        [p.footprint for p in panels], grid_size=1e-6
                    )
                    extra = strip.difference(side.footprint, grid_size=1e-6)
                    neighbours = tree.query(strip, "dwithin", max(widths) / 2)
                    if (
                        not occupied.intersects(strip)
                        and extra.intersection(area, grid_size=1e-6).area < 1e-6
                        and not len(obstacles.query(strip, "intersects"))
                        and all(
                            (extra if j == index else strip).distance(
                                tree.geometries[j]
                            )
                            > widths[j] / 2
                            for j in neighbours
                            if j != branch
                        )
                    ):
                        exits.extend(panels)
                        area = area.union(strip, grid_size=1e-6)
                        continue
                exits.append(side)
            yield stair, tuple(exits), axis
            occupied = occupied.union(area)
            break
