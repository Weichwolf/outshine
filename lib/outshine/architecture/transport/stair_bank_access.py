"""Connect a street landing to a free raised walk across a graded road."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    path_material,
    route_area,
)
from outshine.terrain.wall_ground import WallGround

from .bank_crossing import connected_crossings
from .passage_pavement import MAXIMUM_GRADE
from .stair_bank_junction import bank_junction
from .stair_continuations import ExitApron, _eligible
from .stair_walk_profile import WalkPanel
from .stairs import GROUND_FLIGHT_LIMIT, GROUND_LANDING_M, fit_stairway_with_rest

# Limit retained cuts independently of the grade limit on walking surfaces.
_MAX_RETAINED_M = 3.0


def _opposite(landing, pavement, benches):
    start, normal = landing.rim, landing.direction
    ray = shapely.LineString([start, start + 12 * normal])
    for part in shapely.get_parts(ray.intersection(pavement)):
        if part.length < GROUND_LANDING_M or part.distance(shapely.Point(start)) > 2e-6:
            continue
        for bench in benches:
            if bench.footprint.buffer(2e-6).covers(part):
                mesh = bench.mesh
                street = WallGround.from_triangles(
                    mesh.vertices[mesh.triangles]
                ).heights
                curb = np.array(part.coords[-1])
                stations = int(np.ceil(part.length / 0.1))
                across = np.linspace(start, curb, stations + 1)
                tangent = normal[::-1] * [1, -1]
                offsets = np.linspace(-0.5, 0.5, 9) * PASSAGE_WIDTH_M
                strip = across[:, None] + offsets[None, :, None] * tangent
                z = street(strip.reshape(-1, 2)).reshape(strip.shape[:2])
                if np.isfinite(z).all() and np.max(abs(np.diff(z, axis=0))) <= (
                    MAXIMUM_GRADE * part.length / stations + 1e-6
                ):
                    yield curb, street


def _landing(edge, back, level, material):
    a, b = edge
    c, d = back
    return WalkPanel(
        shapely.Polygon([a, b, d, c]),
        shapely.LineString(edge),
        level,
        GROUND_LANDING_M,
        material,
        a,
        np.zeros(2),
        shapely.MultiLineString([[a, c], [b, d]]),
    )


def _blend(edge, rim, level, material, direction, height):
    return ExitApron(
        shapely.Polygon([*edge, *rim[::-1]]),
        shapely.LineString(edge),
        level,
        np.linalg.norm(rim[0] - edge[0]),
        material,
        rim.mean(axis=0),
        direction,
        height,
    )


def _fit(curb, normal, street, pavement, points, width, material, height):
    node, bend = points
    delta = bend - node
    length = np.linalg.norm(delta)
    if length < 3 * width + GROUND_LANDING_M:
        return
    along = delta / length
    tangent = normal[::-1] * [1, -1]
    if tangent @ along < 0:
        tangent *= -1
    if tangent @ along < 0.98:
        return
    half = width / 2
    offset = (node - curb) @ tangent
    if not half < offset < 2 * width:
        return
    start = node - along * ((offset - half) / (tangent @ along))
    end = node + width * along
    reach = (start - curb) @ normal - half
    if not GROUND_LANDING_M <= reach <= 2 * width:
        return
    lip = np.array([curb + half * tangent, curb - half * tangent])
    if not pavement.boundary.buffer(2e-6).covers(shapely.LineString(lip)):
        return
    z = street(np.linspace(*lip, 17))
    floor = z.max() + 0.01 * reach
    if not np.isfinite(z).all() or floor - z.min() > MAXIMUM_GRADE * reach:
        return
    # Keep the first turn level and leave the bend in the existing path intact.
    inner = end + along * GROUND_LANDING_M
    outer = bend - half * along
    side = along[::-1] * [1, -1] * half
    rim = np.array([outer + side, outer - side])
    levels = height(np.linspace(*rim, 17))
    budget = MAXIMUM_GRADE * np.linalg.norm(outer - inner)
    top = min(height(inner[None])[0], levels.min() + budget)
    if (
        not np.isfinite(levels).all()
        or levels.max() - top > budget
        or top - floor < 0.6
    ):
        return
    axis = shapely.LineString([start, end])
    flight = fit_stairway_with_rest(
        axis,
        width,
        floor,
        top,
        material,
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if flight is None:
        return
    lower, upper = (np.asarray(p.edge) for p in flight.ports)
    near, far = lower[np.argsort((lower - curb) @ normal)]
    base = lip + reach * normal
    # The inside corner belongs to both the turning square and the drain slope.
    base[0] = near
    back = far - width * tangent
    turn = WalkPanel(
        shapely.Polygon([near, far, back, base[1]]),
        shapely.LineString(lower),
        floor,
        width,
        material,
        start,
        np.zeros(2),
        shapely.LineString([far, back, base[1]]),
    )
    if (upper[0] - end) @ side < 0:
        upper = upper[::-1]
    cut = upper + GROUND_LANDING_M * along
    panels = (
        _blend(base, lip, floor, material, -normal, street),
        turn,
        _landing(upper, cut, top, material),
        _blend(cut, rim, top, material, along, height),
    )
    # Sample the boundaries on the fitted bench and on untouched terrain
    # beyond its edge. The low rear corner can be deeper than the flight.
    for piece, level, panel in [
        *(
            (foot, z, None)
            for foot, z in zip(flight.treads, flight.heights, strict=True)
        ),
        *((panel.footprint, None, panel) for panel in panels),
    ]:
        xy = shapely.get_coordinates(piece.segmentize(0.25))
        ground = street(xy)
        outside = ~np.isfinite(ground)
        if outside.any():
            ground[outside] = height(xy[outside])
        if panel is not None:
            level = panel.heights(np.column_stack((xy, ground)))
        depth = ground - level
        if not np.isfinite(depth).all() or np.max(abs(depth)) > _MAX_RETAINED_M:
            return
    yield flight, panels, axis


def _available(areas, domain, pavement, protected, occupied):
    area = shapely.union_all(areas, grid_size=1e-6)
    if (
        area.geom_type != "Polygon"
        or area.interiors
        or not domain.covers(area)
        or area.area < sum(a.area for a in areas) - 1e-5
        or area.intersection(pavement).area > 1e-5
        or protected.query(area, predicate="intersects").size
        or any(area.intersects(other) for other in occupied)
    ):
        return None
    return area


def _bank_stairs(landings, benches, routes, pavement, domain, blockers, height):
    paths = [
        (part, tags, width)
        for line, tags in routes
        if tags.get("class") == "path" and (width := at_grade_width(tags))
        for part in shapely.get_parts(line)
        if part.geom_type == "LineString" and part.intersects(domain)
    ]
    protected = shapely.STRtree(list(blockers))
    occupied = []
    for landing in landings:
        for curb, street in _opposite(landing, pavement, benches):
            for line, tags, width in paths:
                if width < GROUND_LANDING_M or not _eligible(tags):
                    continue
                ends = np.array([line.coords[0], line.coords[-1]])
                distances = np.linalg.norm(ends - curb, axis=1)
                if distances.min() > 4 * width:
                    continue
                coords = (
                    line.coords[:] if distances.argmin() == 0 else line.coords[::-1]
                )
                points = np.array(coords[:2])
                for flight, panels, axis in _fit(
                    curb,
                    landing.direction,
                    street,
                    pavement,
                    points,
                    width,
                    path_material(tags),
                    height,
                ):
                    areas = [flight.footprint, *(panel.footprint for panel in panels)]
                    area = _available(areas, domain, pavement, protected, occupied)
                    if (
                        area is None
                        or (
                            len(coords) > 2
                            and shapely.LineString(coords[1:]).distance(area)
                            < width / 2 - 1e-5
                        )
                        or any(
                            other is not line
                            and other.dwithin(area, w / 2)
                            and area.intersects(route_area(other, w))
                            for other, _, w in paths
                        )
                    ):
                        continue

                    def fitted_height(xy, surface=street):
                        levels = surface(xy)
                        outside = ~np.isfinite(levels)
                        if outside.any():
                            levels[outside] = height(xy[outside])
                        return levels

                    side = None
                    for branch, link, additions, entry in bank_junction(
                        line, coords, paths, panels[-1], width, pavement, fitted_height
                    ):
                        pieces = [
                            flight.footprint,
                            branch.footprint,
                            entry.footprint,
                            *(p.footprint for p in (*panels[:-1], *additions)),
                        ]
                        combined = _available(
                            pieces, domain, pavement, protected, occupied
                        )
                        if combined is None:
                            continue
                        area = combined
                        panels = (*panels[:-1], *additions)
                        side = branch, (entry,), link
                        break
                    occupied.append(area)
                    yield flight, panels, axis, side


def bank_stairs(landings, benches, routes, pavement, domain, blockers, height):
    accesses = tuple(
        _bank_stairs(landings, benches, routes, pavement, domain, blockers, height)
    )
    if accesses:
        yield from connected_crossings(
            accesses, benches, routes, pavement, domain, blockers, height
        )
