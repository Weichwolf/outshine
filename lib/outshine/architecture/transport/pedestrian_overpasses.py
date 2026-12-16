"""Fit freestanding walking decks to mapped flights over surface corridors."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.route_sections import route_sections
from outshine.terrain.ground_surface import ROAD_WIDTH, path_material

from .bridges import cap_mesh, edge_guards, slab, slab_walls
from .rail_hardware import RAIL_TOP_ABOVE_BED
from .rail_parameters import BALLAST_DEPTH
from .road_bridges import BridgeGround, _lower_routes
from .route_graph import NON_PUBLIC
from .stairs import Stairway, draw_suspended_stair, fit_stairway

DECK_DEPTH_M = 0.45
CORRIDOR_MARGIN_M = 0.15
MAX_SUPPORT_SPAN_M = 30.0
PIER_RADIUS_M = 0.24
PIER_POSITION_TOLERANCE_M = 1e-5
WIDTH_M = ROAD_WIDTH["path"]
CORRIDOR_RISE = dict.fromkeys(("rail", "transit"), BALLAST_DEPTH + RAIL_TOP_ABOVE_BED)


@dataclass(frozen=True)
class PedestrianOverpass:
    footprint: shapely.Polygon
    elevation: float
    layer: int
    material: str
    source: shapely.LineString | shapely.MultiLineString
    flights: tuple[shapely.LineString, ...]
    stairs: tuple[Stairway, ...]
    lower_routes: shapely.Geometry
    supports: tuple[tuple[np.ndarray, shapely.Polygon], ...]
    replaced_walk: shapely.LineString | None = None
    river_outline: shapely.Polygon | None = None
    river_approaches: tuple[shapely.LineString, ...] = ()

    def height(self, xy):
        return np.full(len(xy), self.elevation)

    def soffit(self, xy):
        return np.full(xy.shape[:-1], self.elevation - DECK_DEPTH_M)

    @property
    def contacts(self):
        return tuple(shapely.LineString(stair.ports[-1].edge) for stair in self.stairs)


def _source_paths(features, extent):
    walks, flights = {}, defaultdict(dict)
    for name, shape, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("level")
            or tags.get("indoor")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not shape.geom_type.endswith("LineString")
        ):
            continue
        layer, role = tags.get("layer", 0), tags.get("brunnel")
        walk = tags.get("subclass")
        upper = (
            role == "bridge"
            and layer >= 0
            and walk in {"footway", "pedestrian", "path"}
        )
        stair = not role and not layer and walk == "steps"
        if not (upper or stair):
            continue
        for part in shapely.get_parts(shape):
            if not extent.covers(part):
                continue
            path = shapely.set_precision(part, 1e-6)
            if path.is_empty:
                continue
            key = shapely.normalize(path)
            if upper:
                walks[key] = (path, max(layer, 1), path_material(tags))
            else:
                flights[path.coords[0]][key] = path
                flights[path.coords[-1]][key] = shapely.reverse(path)
    return walks.values(), flights


def _fit_stairs(paths, ground, elevation, material):
    stairways = []
    for path in paths:
        coords = np.asarray(path.coords)
        stations = np.r_[0.0, np.linalg.norm(np.diff(coords, axis=0), axis=1).cumsum()]
        bottom = ground.height(coords[:1])[0]
        if bottom >= elevation - 0.10:
            return ()
        levels = np.interp(stations, [0, stations[-1]], [bottom, elevation])
        stair = fit_stairway(path, WIDTH_M, lambda xy, levels=levels: levels, material)
        if stair is None:
            return ()
        stairways.append(stair)
    return tuple(stairways)


def _independent_routes(lower, flights):
    owned = set(shapely.normalize(flights))
    for route, tags in lower:
        if tags.get("class") != "path" or tags.get("subclass") != "steps":
            yield route, tags
            continue
        for part in shapely.get_parts(route):
            if shapely.normalize(shapely.set_precision(part, 1e-6)) not in owned:
                yield part, tags


def walking_deck_footprint(path, flights):
    guide = route_sections(path, WIDTH_M, spread_miters=True)
    if guide is None:
        return None
    _, sections, _, _ = guide
    # Join the cut edges of the stair and the deck at the same cross section.
    for end, flight in enumerate(flights):
        nodes = np.asarray(flight.coords)[-2:]
        forward = nodes[1] - nodes[0]
        side = forward[::-1] * [1, -1] / np.linalg.norm(forward)
        sections[(0, -1)[end]] = nodes[1] + np.outer(
            [1, -1] if end == 0 else [-1, 1], side * (WIDTH_M / 2)
        )
    border = np.r_[sections[:, 0], sections[::-1, 1]]
    footprint = shapely.Polygon(border)
    if not footprint.is_valid:
        return None
    return shapely.set_precision(footprint, 1e-6)


def walking_deck_supports(path, footprint, forbidden):
    support = []
    for endpoint in (0.0, path.length):
        for reach in np.linspace(0.65, min(3.5, path.length / 3), 7):
            mark = reach if endpoint == 0 else endpoint - reach
            point = path.interpolate(mark)
            pier = point.buffer(PIER_RADIUS_M, quad_segs=2)
            if footprint.covers(pier) and not forbidden.intersects(pier):
                support.append((mark, (shapely.get_coordinates(point)[0], pier)))
                break
    if len(support) != 2:
        return ()
    (first, left), (last, right) = support
    if last - first <= MAX_SUPPORT_SPAN_M:
        return left, right

    margin = PIER_RADIUS_M + PIER_POSITION_TOLERANCE_M
    available = path.intersection(footprint.buffer(-margin)).difference(
        forbidden.buffer(margin)
    )
    intervals = sorted(
        sorted(path.project(shapely.get_point(part, end)) for end in (0, -1))
        for part in shapely.get_parts(available)
        if part.geom_type == "LineString" and not part.is_empty
    )
    if not intervals:
        return ()
    starts, ends = np.asarray(intervals).T
    result = [left]
    while last - first > MAX_SUPPORT_SPAN_M:
        reach = first + MAX_SUPPORT_SPAN_M
        index = int(np.searchsorted(starts, reach, side="right")) - 1
        if index < 0:
            return ()
        mark = min(reach, ends[index])
        if mark - first <= 2 * PIER_RADIUS_M:
            return ()
        point = path.interpolate(mark)
        pier = point.buffer(PIER_RADIUS_M, quad_segs=2)
        if not footprint.covers(pier) or forbidden.intersects(pier):
            return ()
        result.append((shapely.get_coordinates(point)[0], pier))
        first = mark
    return (*result, right)


def _fit(path, layer, material, flights, ground, lower, occupied):
    footprint = walking_deck_footprint(path, flights)
    if (
        footprint is None
        or footprint.is_empty
        or footprint.intersection(occupied).area > 1e-6
    ):
        return None
    under = tuple(
        _lower_routes(
            footprint, (), (), _independent_routes(lower, flights), rise=CORRIDOR_RISE
        )
    )
    if not under:
        return None
    elevation = max(
        ground.maximum(footprint) + DECK_DEPTH_M,
        *(
            ground.maximum(area) + clearance + DECK_DEPTH_M + CORRIDOR_MARGIN_M
            for area, clearance, _ in under
        ),
    )
    stairs = _fit_stairs(flights, ground, elevation, material)
    if not stairs or any(
        stair.footprint.intersection(footprint.union(occupied)).area > 1e-6
        for stair in stairs
    ):
        return None
    if stairs[0].footprint.intersection(stairs[1].footprint).area > 1e-6:
        return None
    forbidden = shapely.union_all([area for _, _, area in under])
    if any(stair.footprint.intersection(forbidden).area > 1e-6 for stair in stairs):
        return None
    support = walking_deck_supports(path, footprint, forbidden)
    if not support:
        return None
    return PedestrianOverpass(
        footprint,
        elevation,
        layer,
        material,
        path,
        tuple(shapely.normalize(flight) for flight in flights),
        stairs,
        shapely.union_all([area for area, _, _ in under]),
        support,
    )


def mapped_walking_decks(features, extent):
    walks, flights = _source_paths(features, extent)
    for path, layer, material in walks:
        ends = [
            tuple(flights[point].values())
            for point in (path.coords[0], path.coords[-1])
        ]
        if any(len(options) != 1 for options in ends) or ends[0][0].equals(ends[1][0]):
            continue
        yield (
            path,
            layer,
            material,
            tuple(shapely.reverse(options[0]) for options in ends),
        )


def plan_pedestrian_overpasses(source, extent, vertices, quads, occupied):
    ground, lower = None, None
    result = []
    for path, layer, material, flights in mapped_walking_decks(source.features, extent):
        if lower is None:
            lower = getattr(source, "road_bridge_context", (None, None))[1]
            if lower is None:
                lower = [
                    (shape, tags)
                    for name, shape, tags in source.features
                    if name == "transportation"
                    and not tags.get("brunnel")
                    and not tags.get("layer")
                    and shape.geom_type.endswith("LineString")
                ]
        if not any(
            axis.crosses(path) for axis, tags in lower if tags.get("class") != "path"
        ):
            continue
        if ground is None:
            ground = BridgeGround(source, vertices, quads)
            occupied = shapely.union_all(occupied)
        bridge = _fit(
            path,
            layer,
            material,
            flights,
            ground,
            lower,
            occupied,
        )
        if bridge is not None:
            result.append(bridge)
            occupied = shapely.union_all(
                [occupied, bridge.footprint, *(s.footprint for s in bridge.stairs)]
            )
    return tuple(result)


def draw_pedestrian_overpass(meshes, bridge, ground):
    footprint = shapely.orient_polygons(bridge.footprint)
    vertices, faces = cap_mesh(footprint, bridge.height)
    first = len(meshes.get(bridge.material, ((), ()))[1])
    meshes.add(bridge.material, vertices, faces)
    meshes.add("bridge deck", vertices - [0, 0, DECK_DEPTH_M], faces[:, ::-1])
    slab_walls(meshes, "bridge deck", footprint, bridge.height, DECK_DEPTH_M)
    edge_guards(meshes, footprint, bridge, bridge.contacts, all_edges=True)
    for stair in bridge.stairs:
        draw_suspended_stair(meshes, stair, DECK_DEPTH_M)
    top = bridge.elevation - DECK_DEPTH_M
    for _, pier in bridge.supports:
        base = np.min(ground(shapely.get_coordinates(pier)))
        if top > base:
            slab(
                meshes,
                "bridge deck",
                pier,
                lambda xy: np.full(len(xy), top),
                top - base + 0.20,
            )
    return slice(first, first + len(faces))
