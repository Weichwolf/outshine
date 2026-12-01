"""Mount source-qualified indoor routes at an existing public walking surface."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.buildings.indoor_platforms import (
    IndoorPlatform,
    draw_indoor_platform,
    fit_indoor_platform,
)
from outshine.architecture.buildings.indoor_route import (
    SLAB_DEPTH_M,
    IndoorRoute,
    draw_indoor_route,
    fit_indoor_route,
    indoor_clearance,
)
from outshine.architecture.buildings.indoor_stairs import plan_indoor_escalators
from outshine.terrain.ground_surface import SOIL_MATERIALS, indexed_surface_elevations
from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.route_graph import NON_PUBLIC

APRON_REACH_M = 0.65
PORTAL_SEARCH_M = 0.30
MAXIMUM_APRON_GRADE = 0.08
WALK_MATERIALS = ("sidewalk", "paving", "unpaved path", *SOIL_MATERIALS)
PROTECTED_MATERIALS = (
    "road",
    "unpaved road",
    "rail ballast",
    "rail head",
    "rail sleeper",
    "water",
    "bridge deck",
)


@dataclass(frozen=True, slots=True)
class MountedIndoorRoute:
    route: IndoorRoute
    apron: shapely.Polygon
    outer: np.ndarray
    direction: np.ndarray
    platform: IndoorPlatform | None = None

    def clearances(self):
        route = indoor_clearance(self.route, self.apron)
        return (route,) if self.platform is None else (route, self.platform.clearance())

    def heights(self, xy):
        edge = np.asarray(self.route.exit.ports[-1].coords)
        frame = np.column_stack((APRON_REACH_M * self.direction, edge[1] - edge[0]))
        step, across = np.clip(np.linalg.solve(frame, (xy - edge[0]).T), 0, 1)
        end = self.outer[0, 2] + across * (self.outer[1, 2] - self.outer[0, 2])
        return self.route.exit.height + step * (end - self.route.exit.height)


def _walk_surface(meshes):
    surfaces = [
        indexed_surface_elevations(meshes[name])
        for name in WALK_MATERIALS
        if name in meshes and meshes[name][1]
    ]
    if not surfaces:
        return lambda xy: np.full(len(xy), -np.inf)
    return lambda xy: np.max([sample(xy) for sample in surfaces], axis=0)


def _outdoor_lead(way, door):
    tags = way["tags"]
    if (
        tags.get("highway") not in {"footway", "path", "pedestrian"}
        or tags.get("indoor") == "yes"
        or tags.get("tunnel") not in {None, "no"}
        or tags.get("bridge") not in {None, "no"}
        or tags.get("level") not in {None, 0, "0"}
        or tags.get("layer") not in {None, 0, "0"}
        or tags.get("access") in NON_PUBLIC
        or tags.get("foot") in NON_PUBLIC
        or len(way["nodes"]) < 2
    ):
        return None
    if door == way["nodes"][0]:
        return way["nodes"][1]
    if door == way["nodes"][-1]:
        return way["nodes"][-2]
    return None


def _fit_route(record, source, outside):
    nodes = {n["id"]: (n["lon"], n["lat"]) for n in record["nodes"]}
    by_id = {w["id"]: w for w in record["ways"]}
    selection = record["itinerary"]
    if not selection or any(way not in by_id for way, _, _ in selection):
        return None
    door = selection[-1][2]
    street = by_id.get(record["surface_way"])
    neighbour = _outdoor_lead(street, door) if street is not None else None
    transfer = by_id.get(record["escalator"])
    if neighbour not in nodes or door not in nodes or transfer is None:
        return None
    place, peer = source.metric(*np.array([nodes[door], nodes[neighbour]]).T)
    direction = peer - place
    length = np.linalg.norm(direction)
    if length < APRON_REACH_M:
        return None
    direction /= length
    height = outside(place[None])[0]
    rise = record["rise_m"]
    if not np.isfinite([height, rise]).all() or rise <= 0:
        return None
    low, high = record["landings"]
    landings = {
        (low[0], float(low[1])): height - rise,
        (high[0], float(high[1])): height,
    }
    escalators = plan_indoor_escalators(
        nodes,
        by_id.values(),
        landings,
        source.metric,
        width=record.get("tread_width_m", 1.0),
    )
    if (flight := escalators.get(transfer["id"])) is None:
        return None
    itinerary = [(by_id[w], a, b) for w, a, b in selection]
    route = fit_indoor_route(nodes, itinerary, flight, source.metric)
    if route is None or route.exit.height != height:
        return None
    return route, direction, nodes, by_id


def _place_route(route, direction, shells, extent, outside):
    edge = np.asarray(route.exit.ports[-1].coords)
    transverse = edge[1] - edge[0]
    if abs(direction @ transverse) > 0.25 * np.linalg.norm(transverse):
        return None
    door = shapely.LineString(edge)
    center = door.centroid
    hosts = [
        shell
        for shell in shells
        if shell.boundary.distance(center) <= PORTAL_SEARCH_M
        and shell.intersection(route.exit.footprint).area
        >= 0.9 * route.exit.footprint.area
    ]
    if len(hosts) != 1:
        return None
    outer = edge + APRON_REACH_M * direction
    step = shapely.Polygon(np.r_[edge, outer[::-1]])
    shell = hosts[0]
    if (
        not step.is_valid
        or step.area <= 1e-6
        or shell.intersection(shapely.LineString(outer)).length > 1e-6
        or not extent.covers(
            shapely.union_all([step, route.approach.footprint, route.exit.footprint])
        )
    ):
        return None
    height = outside(outer)
    if not np.isfinite(height).all() or np.any(
        np.abs(height - route.exit.height) > MAXIMUM_APRON_GRADE * APRON_REACH_M
    ):
        return None
    return MountedIndoorRoute(route, step, np.c_[outer, height], direction)


def _clear_of_infrastructure(clearance, meshes):
    for name in PROTECTED_MATERIALS:
        if name in meshes:
            vertices, faces = meshes[name]
            points = np.asarray(vertices)
            if clearance.subtract(points, faces)[0] is not points:
                return False
    return True


def plan_mounted_indoor_routes(meshes, source, extent, forms):
    records = getattr(source, "indoor_routes", ())
    if not records or not forms:
        return ()
    outside = _walk_surface(meshes)
    shells = tuple(dict.fromkeys(f.polygon for f in forms))
    accepted = []
    occupied = shapely.Polygon()
    for record in records:
        fit = _fit_route(record, source, outside)
        if fit is None:
            continue
        route, direction, nodes, ways = fit
        if (mounted := _place_route(route, direction, shells, extent, outside)) is None:
            continue
        footprint = shapely.union_all(
            [
                route.approach.footprint,
                route.exit.footprint,
                shapely.Polygon(np.r_[route.shaft[:, 0], route.shaft[::-1, 1]]),
                mounted.apron,
            ]
        )
        if footprint.intersection(occupied).area > 1e-5:
            continue
        if not _clear_of_infrastructure(mounted.clearances()[0], meshes):
            continue
        if platform_record := record.get("platform"):

            def position(ids, coordinates=nodes):
                return source.metric(*np.array([coordinates[node] for node in ids]).T)

            platform = fit_indoor_platform(
                route,
                platform_record,
                ways,
                position,
                record["itinerary"][0][1],
                extent,
                source.height,
                buffer_nodes={
                    n["id"]
                    for n in record["nodes"]
                    if n.get("tags", {}).get("railway") == "buffer_stop"
                },
            )
            if (
                platform is not None
                and platform.hall.intersection(occupied).area <= 1e-5
                and _clear_of_infrastructure(platform.clearance(), meshes)
            ):
                mounted = replace(mounted, platform=platform)
                footprint = footprint.union(platform.hall)
        occupied = occupied.union(footprint)
        accepted.append(mounted)
    return tuple(accepted)


def draw_mounted_indoor_routes(meshes, routes, clearances):
    for name in WALK_MATERIALS:
        if name not in meshes:
            continue
        vertices, faces = meshes[name]
        for clearance in clearances:
            vertices, faces = clearance.subtract(vertices, faces)
        meshes[name] = vertices.tolist(), faces.tolist()
    for mounted in routes:
        draw_indoor_route(meshes, mounted.route)
        slab(meshes, "paving", mounted.apron, mounted.heights, SLAB_DEPTH_M)
        if mounted.platform is not None:
            draw_indoor_platform(meshes, mounted.platform)
