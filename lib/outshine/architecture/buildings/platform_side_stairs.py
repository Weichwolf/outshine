"""Fit parallel stairs from open elevated platforms to existing pavement."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    StairPort,
    fit_stairway_with_rest,
)
from outshine.architecture.transport.viaduct_stairs import (
    ViaductStair,
    stair_pier,
)
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import indexed_surface_elevations

WIDTH = 2.0
SETBACK = 0.5


@dataclass(frozen=True)
class _Turn:
    origin: np.ndarray
    gradient: np.ndarray
    level: float

    def height(self, xy):
        return self.level + (xy - self.origin) @ self.gradient


def _turn(platform, corner, along, out):
    back = corner - WIDTH * along
    edge = np.stack([corner, back])
    top, rear = platform.heights(edge)
    slope = (top - rear) / WIDTH
    if not np.isfinite(slope) or abs(slope) > MAXIMUM_GRADE:
        return None
    turn = _Turn(corner, along * slope, top)
    xy = np.vstack((edge, edge[::-1] + out * (WIDTH + SETBACK)))
    footprint = shapely.Polygon(xy)
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    if not shapely.is_ccw(footprint.exterior):
        faces = faces[:, ::-1]
    surface = Mesh(np.c_[xy, turn.height(xy)], faces)
    return turn, footprint, surface, shapely.LineString(edge)


def _from_pavement(axis, top, pave, paved, ground):
    toe, head = np.asarray(axis.coords)
    bottom = pave(toe[None])[0]
    if not np.isfinite(bottom) or top <= bottom + 0.5:
        return None
    stair = fit_stairway_with_rest(
        axis,
        WIDTH,
        bottom,
        top,
        "station terrazzo",
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if stair is None or stair.heights[1] <= bottom:
        return None
    # Use the existing level pavement through the first riser. Duplicating
    # the bottom tread would put two coplanar surfaces at the transition.
    edge = stair.sections[1]
    apron = shapely.Polygon(
        np.vstack((edge, edge[::-1] + (toe - head) / axis.length * GROUND_LANDING_M))
    )
    if not paved.covers(apron):
        return None
    z = pave(shapely.get_coordinates(shapely.segmentize(apron, 0.2)))
    if not np.isfinite(z).all() or np.max(np.abs(z - bottom)) > 0.01:
        return None
    terrain = ground(stair.sections[1:].reshape(-1, 2)).reshape(-1, 2)
    if not np.isfinite(terrain).all() or np.any(
        terrain > stair.heights[:, None] + 0.01
    ):
        return None
    port = StairPort(tuple(edge.mean(axis=0)), edge, bottom)
    return replace(
        stair,
        treads=stair.treads[1:],
        heights=stair.heights[1:],
        footprint=shapely.union_all(stair.treads[1:]),
        sections=stair.sections[1:],
        ports=(port, stair.ports[-1]),
    ), apron


def _options(platform, extent, blocked, ground, pave, paved):
    rim = shapely.orient_polygons(platform.footprint).exterior
    boarding = shapely.union_all(platform.boarding_edges)
    for a, b in pairwise(np.asarray(rim.coords)):
        length = np.linalg.norm(b - a)
        if length < 2 * WIDTH:
            continue
        direction = (b - a) / length
        out = direction[[1, 0]] * [1, -1]
        for end, along in ((a, -direction), (b, direction)):
            for offset in np.arange(WIDTH, length - WIDTH, WIDTH):
                corner = end - along * offset
                head = corner + out * (SETBACK + WIDTH / 2)
                landing = _turn(platform, corner, along, out)
                if landing is None:
                    continue
                turn, footprint, surface, mouth = landing
                if (
                    boarding.dwithin(mouth, WIDTH)
                    or blocked.intersection(footprint).area > 1e-5
                ):
                    continue
                rise = turn.level - ground(head[None])[0]
                if not np.isfinite(rise) or rise <= 0.5:
                    continue
                flights = int(np.ceil(rise / (GROUND_FLIGHT_LIMIT * 0.16)))
                run = rise / 0.16 * 0.31 + (flights - 1) * GROUND_LANDING_M
                for scale in (1.0, 0.9, 1.1):
                    axis = shapely.LineString([head + along * run * scale, head])
                    fitted = _from_pavement(axis, turn.level, pave, paved, ground)
                    if fitted is None:
                        continue
                    stair, apron = fitted
                    area = shapely.union_all(
                        [footprint, stair.footprint, apron], grid_size=1e-6
                    )
                    if (
                        not extent.covers(area)
                        or blocked.intersection(area).area > 1e-5
                    ):
                        continue
                    pier = stair_pier(stair, ground, paved)
                    if pier is not None:
                        yield (
                            ViaductStair(
                                turn, axis, stair, surface, footprint, mouth, (), *pier
                            ),
                            area,
                            stair.footprint.intersection(paved).area,
                        )


def _combine(groups):
    """Keep every access and minimize the footprint over existing walks."""
    if any(not group for group in groups):
        return ()
    # Every remaining cost is nonnegative. Once a prefix reaches the
    # incumbent, later siblings in cost order cannot improve it either.
    ordered = [sorted(group, key=lambda option: option[2]) for group in groups]
    best = np.inf
    result = ()

    def search(index, chosen, reserved, overlap):
        nonlocal best, result
        if index == len(ordered):
            best, result = overlap, chosen
            return
        for stair, area, cost in ordered[index]:
            if overlap + cost >= best:
                break
            if not any(area.intersects(other) for other in reserved):
                search(index + 1, (*chosen, stair), (*reserved, area), overlap + cost)

    search(0, (), (), 0.0)
    return result


def plan_platform_side_stairs(
    platforms, extent, blocked, ground, pavement, *, halls=None
):
    """Open the guards only for a jointly feasible set of landings."""
    if not len(pavement.triangles):
        return ()
    pave = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    faces = shapely.polygons(pavement.vertices[pavement.triangles, :2])
    paved = shapely.union_all(faces)
    shapely.prepare(paved)
    if halls is None:
        halls = (None,) * len(platforms)
    # A stair may open its own enclosure. Other stations remain occupied.
    buildings = tuple(dict.fromkeys(h for h in halls if h is not None))
    groups = []
    for platform, owner in zip(platforms, halls, strict=True):
        others = [h for h in buildings if h != owner]
        obstacles = shapely.union_all([blocked, *others]) if others else blocked
        groups.append(tuple(_options(platform, extent, obstacles, ground, pave, paved)))
    return _combine(groups) or ()
