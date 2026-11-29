"""Fit a common steep rail profile across mapped surface, bridge and bore sections."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, vstack

from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import terrain_triangles

from .bridge_passages import route_sections
from .bridges import slab, slab_walls
from .passage_pavement import PavementProfile, profile_triangles
from .rail_hardware import RailRecipe, bake_rail_sleepers, build_rail_hardware
from .rail_profiles import ballast_profile
from .road_bridges import BridgeGround, _floor, _lower_routes
from .road_tunnels import (
    LINING_DEPTH,
    TerrainTunnel,
    draw_terrain_tunnel,
    ground_cover_constraints,
    wall_panels,
)
from .viaducts import SLAB_DEPTH

WIDTH_M = 3.0
BORE_CLEARANCE_M = 3.6
MAXIMUM_GRADE = 0.38
MAXIMUM_GRADE_CHANGE = 0.022
TERRAIN_DEPARTURE_M = 2.5
PIER_INTERVAL_M = 18.0
DEFAULT_GAUGE_M = 1.0


@dataclass(frozen=True)
class Funicular:
    axis: shapely.LineString
    footprint: shapely.Polygon
    surface: SurfaceSampler
    points: np.ndarray
    panels: tuple[tuple[str, slice, shapely.Polygon], ...]
    tunnels: tuple[TerrainTunnel, ...]
    cuts: shapely.Geometry
    supports: tuple[shapely.Polygon, ...]
    hardware: tuple

    def height(self, xy):
        return self.surface.partition_heights(np.asarray(xy).reshape(-1, 2))


def _mapped_courses(features, extent):
    parts = {}
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "rail"
            or tags.get("subclass") != "funicular"
        ):
            continue
        role = tags.get("brunnel") or "surface"
        if role not in {"surface", "bridge", "tunnel"}:
            continue
        for line in shapely.get_parts(geometry.intersection(extent, grid_size=1e-6)):
            if line.geom_type == "LineString" and line.length > 0.02:
                parts[shapely.normalize(line)] = role
    ends = defaultdict(list)
    for line in parts:
        for point in (line.coords[0], line.coords[-1]):
            ends[point].append(line)
    seen = set()
    for start, edges in ends.items():
        if len(edges) != 1 or edges[0] in seen:
            continue
        coords, roles, point = [start], [], start
        while True:
            candidates = [line for line in ends[point] if line not in seen]
            if len(candidates) != 1 or len(ends[point]) > 2:
                break
            (line,) = candidates
            seen.add(line)
            nodes = list(line.coords)
            if nodes[-1] == point:
                nodes.reverse()
            coords.extend(nodes[1:])
            point = coords[-1]
            roles.extend([parts[line]] * (len(nodes) - 1))
        if roles and len(ends[point]) == 1:
            axis = shapely.LineString(coords)
            if axis.is_simple:
                yield axis, np.asarray(roles)


def _cover_constraints(roles, station, overlap, crop_ends):
    panel = overlap.sections.min(axis=1)
    covered = np.zeros(len(roles), dtype=bool)
    for start, stop in _runs(roles == "tunnel"):
        width = station[stop] - station[start]
        reach = min(8.0, width / 4)
        entrance = 0.0 if start == 0 and crop_ends[0] else reach
        exit = 0.0 if stop == len(roles) and crop_ends[1] else reach
        covered[start:stop] = (station[start:stop] >= station[start] + entrance) & (
            station[start + 1 : stop + 1] <= station[stop] - exit
        )
    return covered, covered[panel]


def _runs(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return zip(edges[::2], edges[1::2], strict=True)


def _fit_height(axis, roles, guide, ground, quads, lower, crop_ends):
    station, sections, cells, _ = guide
    count = len(station)
    prior = ground.height(sections.mean(axis=1)) + 0.18
    tagged = np.r_[
        0, np.linalg.norm(np.diff(np.asarray(axis.coords), axis=0), axis=1).cumsum()
    ]
    roles = roles[
        np.clip(
            np.searchsorted(tagged, (station[:-1] + station[1:]) / 2) - 1,
            0,
            len(roles) - 1,
        )
    ]
    low, high = np.full(count, -np.inf), np.full(count, np.inf)
    surface = np.r_[roles == "surface", False] | np.r_[False, roles == "surface"]
    low[surface] = prior[surface] - TERRAIN_DEPARTURE_M
    high[surface] = prior[surface] + TERRAIN_DEPARTURE_M
    bridge_forbidden = []
    for start, stop in _runs(roles == "bridge"):
        footprint = shapely.union_all(cells[start:stop], grid_size=1e-6)
        crossings = tuple(_lower_routes(footprint, (), (), lower))
        floor, _ = _floor(
            cells[start:stop], crossings, ground, np.zeros(stop - start + 1), ()
        )
        low[start : stop + 1] = np.maximum(low[start : stop + 1], floor)
        bridge_forbidden.extend(area for _, _, area in crossings)
    if (low > high).any():
        return None
    profile = ballast_profile(
        station,
        sections,
        prior,
        low,
        maximum_grade=MAXIMUM_GRADE,
        maximum_grade_change=MAXIMUM_GRADE_CHANGE,
    )
    faces = terrain_triangles(quads)
    overlap = ground_cover_constraints(
        PavementProfile(
            profile.points,
            profile.faces,
            np.repeat(np.arange(count), 2),
            np.zeros(len(profile.points)),
            prior,
        ),
        ground.index,
        ground.height,
        ground.vertices,
        faces,
    )
    required, rows = _cover_constraints(roles, station, overlap, crop_ends)
    indices, weights = overlap.sections[rows], overlap.road_weights[rows]
    cover = csr_matrix(
        (
            weights.ravel(),
            (np.repeat(np.arange(len(indices)), indices.shape[1]), indices.ravel()),
        ),
        shape=(len(indices), count * 2),
    )
    bounds = [
        (first, None if not np.isfinite(last) else last)
        for (first, _), last in zip(profile.bounds[:count], high, strict=True)
    ] + profile.bounds[count:]
    fit = linprog(
        profile.cost,
        A_ub=vstack((profile.matrix, cover), format="csr"),
        b_ub=np.r_[
            profile.limits, overlap.height[rows] - BORE_CLEARANCE_M - LINING_DEPTH
        ],
        bounds=bounds,
        method="highs",
        options={"time_limit": 2},
    )
    if not fit.success:
        return None
    z = fit.x[:count]
    cover_gap = overlap.height - (z[overlap.sections] * overlap.road_weights).sum(
        axis=1
    )
    panels = overlap.sections.min(axis=1)
    clear = np.full(len(cells), np.inf)
    obstruction = np.full(len(cells), -np.inf)
    np.minimum.at(clear, panels, cover_gap)
    np.maximum.at(obstruction, panels, cover_gap)
    return (
        profile.mesh(fit.x),
        roles,
        required,
        clear,
        obstruction,
        shapely.union_all(bridge_forbidden),
    )


def _build_course(axis, original, extent, ground, quads, lower):
    guide = route_sections(axis, WIDTH_M, spread_miters=True)
    if guide is None or not extent.buffer(2e-6).covers(guide[-1]):
        return None
    clip = extent.buffer(-WIDTH_M / 2 - 0.002).boundary
    crop_ends = (
        shapely.distance(shapely.points(np.asarray(axis.coords)[[0, -1]]), clip) < 2e-6
    )
    fit = _fit_height(axis, original, guide, ground, quads, lower, crop_ends)
    if fit is None:
        return None
    mesh, roles, required, clear, obstruction, forbidden = fit
    station, sections, cells, footprint = guide
    points = mesh.vertices.reshape(-1, 2, 3)
    surface = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    recipe = RailRecipe(gauge_m=DEFAULT_GAUGE_M, sleeper_length_m=2.1)
    hardware, _ = build_rail_hardware(sections.mean(axis=1), 0.0, recipe=recipe)
    if hardware is None:
        return None
    products = []
    for material, part in (
        ("rail head", hardware.rails),
        ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
    ):
        xyz = part.vertices.copy()
        xyz[:, 2] += surface.partition_heights(xyz[:, :2])
        if not np.isfinite(xyz).all():
            return None
        products.append((material, xyz, part.triangles))
    panels, tunnels, cuts, supports = [], [], [], []
    roles = np.where((roles == "bridge") & (obstruction > 1e-6), "abutment", roles)
    for role in ("surface", "bridge", "abutment", "tunnel"):
        for start, stop in _runs(roles == role):
            area = shapely.union_all(cells[start:stop], grid_size=1e-6)
            indices = slice(start, stop + 1)
            if role == "tunnel":
                covered = clear[start:stop] >= BORE_CLEARANCE_M + LINING_DEPTH - 1e-6
                spans = list(_runs(covered))
                middle = (stop - start) // 2
                if not spans or not any(
                    first <= middle < last for first, last in spans
                ):
                    return None
                first, last = next((a, b) for a, b in spans if a <= middle < b)
                if (
                    required[start : start + first].any()
                    or required[start + last : stop].any()
                ):
                    return None
                opening = shapely.union_all(
                    np.r_[cells[start : start + first], cells[start + last : stop]],
                    grid_size=1e-6,
                )
                tunnels.append(
                    TerrainTunnel(
                        area,
                        opening,
                        points[indices],
                        profile_triangles(stop - start + 1, width=2),
                        (first, last),
                        BORE_CLEARANCE_M,
                    )
                )
                cuts.append(opening)
                continue
            panels.append((role, indices, area))
            if role in {"surface", "abutment"}:
                cuts.append(area)
            else:
                for point in shapely.line_interpolate_point(
                    axis,
                    np.arange(
                        station[start] + PIER_INTERVAL_M,
                        station[stop] - 4,
                        PIER_INTERVAL_M,
                    ),
                ):
                    pier = point.buffer(0.30, quad_segs=2)
                    if area.covers(pier) and not forbidden.intersects(pier):
                        supports.append(pier)
    return Funicular(
        axis,
        footprint,
        surface,
        points,
        tuple(panels),
        tuple(tunnels),
        shapely.union_all(cuts, grid_size=1e-6),
        tuple(supports),
        tuple(products),
    )


def plan_funiculars(source, extent, vertices, quads):
    routes = tuple(
        (axis, roles)
        for axis, roles in _mapped_courses(
            source.features, extent.buffer(-WIDTH_M / 2 - 0.002)
        )
        if np.any(roles == "surface")
    )
    if not routes:
        return ()
    ground = BridgeGround(source, vertices, quads)
    lower = [
        (geom, tags)
        for name, geom, tags in source.features
        if name == "transportation"
        and tags.get("subclass") != "funicular"
        and not (tags.get("brunnel") or tags.get("layer"))
        and geom.geom_type.endswith("LineString")
    ]
    return tuple(
        result
        for axis, roles in routes
        if (result := _build_course(axis, roles, extent, ground, quads, lower))
        is not None
    )


def funicular_owned_way(geometry, tracks):
    return any(
        route.axis.intersection(geometry.buffer(0.10)).length
        > min(3.0, 0.7 * geometry.length)
        for route in tracks
        if route.footprint.intersects(geometry)
    )


def funicular_bridge_outline(deck, tracks):
    return any(
        sum(
            shapely.LineString(track.points[indices, :, :2].mean(axis=1))
            .intersection(deck.footprint)
            .length
            for role, indices, area in track.panels
            if role in {"bridge", "abutment"} and area.intersects(deck.footprint)
        )
        >= 0.65 * deck.length
        for track in tracks
    )


def funicular_clearance(tracks):
    floor = np.concatenate(
        [
            track.points.reshape(-1, 3)[profile_triangles(len(track.points), width=2)]
            for track in tracks
        ]
    )
    return ClearanceCut(floor, BORE_CLEARANCE_M)


def draw_funicular(meshes, route, terrain):
    for role, indices, area in route.panels:
        points = route.points[indices]
        faces = profile_triangles(len(points), width=2)
        meshes.add("rail ballast", points.reshape(-1, 3), faces[:, ::-1])
        if role == "bridge":
            bottom = points.reshape(-1, 3) - [0, 0, SLAB_DEPTH]
            meshes.add("bridge deck", bottom, faces)
            slab_walls(
                meshes,
                "bridge deck",
                shapely.orient_polygons(area),
                route.height,
                SLAB_DEPTH,
            )
        else:
            for side in (0, 1):
                rows = points[:, side]
                rim = np.c_[rows[:, :2], terrain(rows[:, :2])]
                edges = np.stack((rows[:-1], rows[1:]), axis=1)
                outside = np.stack((rim[:-1], rim[1:]), axis=1)
                wall_panels(meshes, edges, outside, reverse=side == 0)
    for tunnel in route.tunnels:
        draw_terrain_tunnel(meshes, tunnel, terrain, floor_material="rail ballast")
    for pier in route.supports:
        base = terrain(shapely.get_coordinates(pier)).min()
        levels = route.height(shapely.get_coordinates(pier)) - SLAB_DEPTH
        if np.isfinite(levels).all() and levels.min() > base:
            slab(
                meshes,
                "bridge deck",
                pier,
                lambda xy: route.height(xy) - SLAB_DEPTH,
                levels.max() - base + 0.20,
            )
    for part in route.hardware:
        meshes.add(*part)
