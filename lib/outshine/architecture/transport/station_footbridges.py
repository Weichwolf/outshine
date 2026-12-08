from dataclasses import dataclass
from functools import cached_property
from itertools import product
from math import atan2, pi

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import indexed_surface_elevations

from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .passage_pavement import MAXIMUM_GRADE
from .pedestrian_apron import fit_pedestrian_apron
from .pedestrian_overpasses import CORRIDOR_MARGIN_M, DECK_DEPTH_M
from .road_grade_contacts import pavement_edge_profile, surface_index
from .route_graph import NON_PUBLIC
from .viaducts import DEFAULT_ROAD_CLEARANCE_M

DECK_WIDTH_M = 1.8
SHAFT_DEPTH_M = 2.65
SHAFT_WIDTH_M = 2.6
ENTRANCE_WIDTH_M = 1.6
FOUNDATION_DEPTH_M = 0.65
HORIZONTAL_SEARCH_M = 46.0
SEARCH_STEP_M = 0.5
MAXIMUM_SPAN_M = 17.0
MAXIMUM_APRON_FITS = 24
MARGIN_M = CORRIDOR_MARGIN_M / 3


@dataclass(frozen=True)
class LiftLanding:
    footprint: shapely.Polygon
    lower_door: shapely.LineString
    upper_door: shapely.LineString
    street_contact: shapely.LineString
    apron: Mesh
    apron_footprint: shapely.Polygon
    lower_elevation: float
    foundation_elevation: float


@dataclass(frozen=True)
class StationFootbridge:
    source: shapely.LineString
    source_way: int | None
    source_layer: int
    footprint: shapely.Polygon
    elevation: float
    lifts: tuple[LiftLanding, LiftLanding]

    @property
    def earthworks(self):
        return shapely.union_all(
            [
                area
                for lift in self.lifts
                for area in (lift.footprint, lift.apron_footprint)
            ]
        )

    def height(self, xy):
        return np.full(len(xy), self.elevation)


@dataclass(frozen=True)
class _CrossingFrame:
    origin: np.ndarray
    basis: np.ndarray

    def xy(self, points):
        return self.origin + np.asarray(points) @ self.basis


@dataclass(frozen=True)
class _GroundMeshes:
    road: Mesh
    walk: Mesh

    @cached_property
    def road_index(self):
        return surface_index(self.road)

    @cached_property
    def walk_index(self):
        return surface_index(self.walk)

    @cached_property
    def walk_height(self):
        return indexed_surface_elevations((self.walk.vertices, self.walk.triangles))

    def road_area(self, scope):
        return shapely.union_all(
            self.road_index.geometries[self.road_index.query(scope, "intersects")]
        )


def _public_paths(features, scope, *, bridge=False):
    for name, shape, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "pedestrian", "path"}
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or tags.get("indoor")
            or tags.get("level")
            or not shape.intersects(scope)
        ):
            continue
        if bridge:
            if tags.get("brunnel") != "bridge" or (tags.get("layer") or 1) <= 0:
                continue
        elif tags.get("brunnel") or tags.get("layer"):
            continue
        for axis in shapely.get_parts(shape):
            if axis.geom_type == "LineString" and axis.is_simple and not axis.is_empty:
                yield axis, tags


def _observed_bridge(features, entry):
    ends = shapely.points(
        [aisle.coords[0] for aisle in entry.floor.aisles if aisle.length > 1e-6]
        + [aisle.coords[-1] for aisle in entry.floor.aisles if aisle.length > 1e-6]
    )
    for path, tags in _public_paths(
        features, entry.floor.footprint.buffer(2), bridge=True
    ):
        a = shapely.Point(path.coords[0])
        b = shapely.Point(path.coords[-1])
        first = shapely.dwithin(ends, a, 2e-6).any()
        last = shapely.dwithin(ends, b, 2e-6).any()
        if path.length <= HORIZONTAL_SEARCH_M and first != last:
            yield (
                (path.reverse() if first else path),
                tags.get("id"),
                tags.get("layer") or 1,
            )


def _reached_paths(axes, anchor, scope, pavement, road):
    walks = pavement.difference(road).buffer(0.015)
    parts = shapely.get_parts(shapely.intersection(axes, walks))
    lines = parts[shapely.get_type_id(parts) == 1]
    if not len(lines):
        return shapely.MultiLineString()
    index = shapely.STRtree(lines)
    seeds = index.query(anchor, "dwithin", 1.2)
    start = [
        i
        for i in seeds
        if shapely.shortest_line(anchor, lines[i]).intersection(road).length < 1e-6
    ]
    found = set(start)
    while start:
        adjacent = set(index.query(lines[start.pop()], "dwithin", 0.025)).difference(
            found
        )
        found.update(adjacent)
        start.extend(sorted(adjacent))
    return shapely.union_all(lines[sorted(found)]).intersection(scope)


def _frame(path, road):
    through = shapely.line_merge(path.intersection(road))
    if through.geom_type != "LineString" or not 2.0 <= through.length <= 12.0:
        return None
    axis = np.subtract(path.coords[-1], path.coords[0])
    step = pi / 12
    angle = round(atan2(axis[1], axis[0]) / step) * step
    east = np.array([np.cos(angle), np.sin(angle)])
    return _CrossingFrame(
        np.asarray(through.centroid.coords[0]), np.stack((east, east[::-1] * [-1, 1]))
    )


def _shaft_centres(frame, paths, blocked, side):
    offsets = np.arange(2.25, 9.01, SEARCH_STEP_M) * side
    moves = np.arange(-9, 9.01, SEARCH_STEP_M)
    lo = [SHAFT_DEPTH_M / 2, SHAFT_WIDTH_M / 2]
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * lo
    for x, y in product(offsets, moves):
        centre = np.array([x, y])
        area = shapely.Polygon(frame.xy(centre + corners))
        if not area.intersects(blocked) and area.dwithin(paths, 4.5):
            yield centre, area


def _door_options(frame, centre, paths, blocked, support):
    for normal, depth in zip(
        ((0, 1), (0, -1), (-1, 0), (1, 0)),
        (SHAFT_WIDTH_M, SHAFT_WIDTH_M, SHAFT_DEPTH_M, SHAFT_DEPTH_M),
        strict=True,
    ):
        u = np.asarray(normal)
        v = u[::-1] * [-1, 1]
        door = centre + u * depth / 2
        inside = frame.xy(door + np.outer([-0.5, 0.5], v * ENTRANCE_WIDTH_M))
        for along, side in product(
            np.arange(1.5, 4.51, 0.6), (0, -0.45, 0.45, -0.9, 0.9)
        ):
            seat = door + along * u + side * v
            xy = frame.xy(seat)
            if not shapely.Point(xy).dwithin(paths, 0.95):
                continue
            for skew in (0, -25, 25, -45, 45, -65, 65):
                theta = np.radians(skew)
                bearing = np.cos(theta) * v + np.sin(theta) * u
                outer = frame.xy(
                    seat + np.outer([-0.5, 0.5], bearing * ENTRANCE_WIDTH_M)
                )
                area = shapely.Polygon([inside[0], outer[0], outer[1], inside[1]])
                if not area.is_valid or area.intersection(blocked).area > 1e-7:
                    continue
                seam = shapely.LineString(outer)
                profile = pavement_edge_profile(support.walk, support.walk_index, seam)
                if profile is None:
                    continue
                xyz = shapely.get_coordinates(profile, include_z=True)
                if np.any(
                    abs(np.diff(xyz[:, 2]))
                    > MAXIMUM_GRADE
                    * np.linalg.norm(np.diff(xyz[:, :2], axis=0), axis=1)
                ):
                    continue
                yield (along + abs(side) * 0.3 + abs(skew) * 0.005, area, inside, outer)


def _approach(frame, centre, paths, blocked, support):
    options = sorted(
        _door_options(frame, centre, paths, blocked, support), key=lambda row: row[0]
    )
    height = support.walk_height
    for _, footprint, inside, outer in options[:MAXIMUM_APRON_FITS]:
        level = float(max(height(outer).mean(), height(inside).max() + 0.005))
        if apron := fit_pedestrian_apron(
            footprint, inside, outer, level, support.walk, support.walk_index, height
        ):
            return (
                footprint,
                shapely.LineString(inside),
                shapely.LineString(outer),
                level,
                apron,
            )
    return None


def _sweep(area, floor, top):
    triangles = shapely.get_coordinates(
        shapely.orient_polygons(shapely.constrained_delaunay_triangles(area))
    ).reshape(-1, 4, 2)[:, :3]
    return ClearanceCut(
        np.concatenate((triangles, np.full((*triangles.shape[:2], 1), floor)), axis=2),
        top - floor,
    )


def _collides(area, floor, top, solids):
    volume = _sweep(area, floor, top)
    return any(
        volume.intersects_surface(mesh.vertices, mesh.triangles) for mesh in solids
    )


def _has_span(first, second):
    length, offset = second[0] - first[0] - [SHAFT_DEPTH_M, 0]
    return 2.0 <= length <= MAXIMUM_SPAN_M and abs(offset) <= 0.32 * length


def _try_pair(frame, first, second, support, forbidden, solids):
    west, _ = first
    east, _ = second
    a = west + [SHAFT_DEPTH_M / 2, 0]
    b = east - [SHAFT_DEPTH_M / 2, 0]
    lateral = np.array([0, DECK_WIDTH_M / 2])
    points = frame.xy([a - lateral, b - lateral, b + lateral, a + lateral])
    area = shapely.Polygon(points)
    if area.intersects(forbidden):
        return None
    cap = Mesh(np.c_[points, np.zeros(4)], np.array([[0, 1, 2], [0, 2, 3]]))
    xy, _, ids = surface_overlay(cap, support.road, area)
    if not len(xy):
        return None
    road = float(face_height(support.road, ids, xy).max()) + DEFAULT_ROAD_CLEARANCE_M
    xy, _, ids = surface_overlay(cap, support.walk, area)
    walk = (
        float(face_height(support.walk, ids, xy).max(initial=-np.inf))
        + PEDESTRIAN_HEADROOM_M
    )
    deck = max(road, walk) + DECK_DEPTH_M + MARGIN_M
    if _collides(area, deck - DECK_DEPTH_M, deck + PEDESTRIAN_HEADROOM_M, solids):
        return None
    return (
        area,
        deck,
        (shapely.LineString(points[[0, 3]]), shapely.LineString(points[[1, 2]])),
    )


def _layout(observed, entry, features, support, extent, forbidden, solids, terrain):
    path, way, layer = observed
    scope = path.buffer(HORIZONTAL_SEARCH_M).intersection(extent)
    road = support.road_area(scope)
    frame = _frame(path, road)
    if frame is None:
        return None
    pavement = shapely.union_all(
        support.walk_index.geometries[support.walk_index.query(scope, "intersects")]
    )
    axes = np.array([axis for axis, _ in _public_paths(features, scope)], dtype=object)
    sides = [
        _reached_paths(axes, anchor, scope, pavement, road)
        for anchor in (shapely.Point(path.coords[0]), entry.street_seam.centroid)
    ]
    if any(side.is_empty for side in sides):
        return None
    blocked = shapely.union_all(
        [forbidden, road, *(side.buffer(0.60) for side in sides)]
    )
    towers = [
        _shaft_centres(frame, side, blocked, sign)
        for side, sign in zip(sides, (-1, 1), strict=True)
    ]
    cache = ({}, {})
    pairs = sorted(
        (pair for pair in product(*towers) if _has_span(*pair)),
        key=lambda pair: sum(abs(c[1]) + 0.38 * abs(c[0]) for c, _ in pair),
    )
    for pair in pairs:
        if not all(extent.covers(area) for _, area in pair):
            continue
        fit = _try_pair(frame, *pair, support, forbidden, solids)
        if fit is None:
            continue
        area, deck, seats = fit
        lifts = []
        for i, ((centre, shaft), upper) in enumerate(zip(pair, seats, strict=True)):
            key = tuple(centre)
            if key not in cache[i]:
                cache[i][key] = _approach(
                    frame, centre, sides[i], road.union(forbidden), support
                )
            approach = cache[i][key]
            if approach is None:
                break
            pad, lower, seam, z, apron = approach
            if not extent.covers(pad):
                break
            clear = ClearanceCut(apron.vertices[apron.triangles], PEDESTRIAN_HEADROOM_M)
            if any(
                clear.intersects_surface(mesh.vertices, mesh.triangles)
                for mesh in solids
            ):
                break
            base = min(
                z - FOUNDATION_DEPTH_M,
                float(np.min(terrain(shapely.get_coordinates(shaft)))) - 0.15,
            )
            if not 2.0 <= deck - z <= 12.0 or _collides(
                shaft, base, deck + PEDESTRIAN_HEADROOM_M, solids
            ):
                break
            lifts.append(LiftLanding(shaft, lower, upper, seam, apron, pad, z, base))
        if len(lifts) == 2:
            return StationFootbridge(path, way, layer, area, deck, tuple(lifts))
    return None


def plan_station_footbridges(
    entries, features, road, sidewalk, extent, reserved, solids, terrain
):
    support = _GroundMeshes(road, sidewalk)
    planned = []
    for entry in entries:
        for observed in _observed_bridge(features, entry):
            crossing = _layout(
                observed, entry, features, support, extent, reserved, solids, terrain
            )
            if crossing is not None:
                planned.append(crossing)
                reserved = shapely.union_all(
                    [reserved, crossing.footprint, crossing.earthworks]
                )
    return tuple(planned)
