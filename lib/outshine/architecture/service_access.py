"""Replace an unfitted terminal service ramp with a checked ground-level bay."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import (
    add_polygon_cap,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.triangle_projection import height_on_triangles
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    partition_triangles,
)

from .buildings.loading_gate import draw_loading_gate
from .transport.bridges import slab
from .transport.heights import _face_gradients
from .transport.road_grades import GRADE_LIMITS
from .transport.route_graph import NON_PUBLIC
from .transport.route_tiles import geography
from .transport.service_maneuver import ServiceManeuver, service_maneuver

BAY_WIDTH_M = 4.2
BAY_DEPTH_M = 2.8
APRON_DEPTH_M = 1.4
APRON_FLARE_M = 0.8
BAY_HEADROOM_M = 2.8
LINTEL_DEPTH_M = 0.24
PORTAL_PROJECTION_M = 0.18
CONCRETE = "bridge structural concrete"
DRIVEWAY_MOUTH_M = 6.5
JOIN_INSET_M = 0.04
MAX_ACCESS_REACH_M = 24.0
MAX_RETAINED_EDGE_M = 1.5
MAX_ROAD_CONTACTS = 32
MAX_NETWORK_NODES = 512
GROUND_ROUTE = ("land", 0, "", "", False)
PROTECTED_SURFACES = (*ROUTE_MATERIALS[1:], "rail ballast", "tram slab")


@dataclass(frozen=True, slots=True)
class ServiceAccess:
    source: int
    original: shapely.LineString
    feeder: int
    building: shapely.Polygon
    approach: shapely.Polygon
    bay: shapely.Polygon
    mouth: shapely.LineString
    portal: shapely.LineString
    landing: np.ndarray
    frontage: np.ndarray
    parking: shapely.Polygon
    floor_m: float
    pavement: Mesh
    maneuver: ServiceManeuver

    def opening(self):
        corners = np.asarray(self.bay.exterior.coords)[:4].copy()
        outward = (corners[0] - corners[3]) / BAY_DEPTH_M
        corners[:2] += PORTAL_PROJECTION_M * outward
        points = corners[[[0, 1, 2], [0, 2, 3]]]
        lower = np.dstack((points, np.full(points.shape[:2], self.floor_m - 0.02)))
        return ClearanceCut(lower, BAY_HEADROOM_M + 0.04)


class PavementSurface:
    def __init__(self, mesh):
        points, faces = map(np.asarray, mesh)
        triangles = points[faces]
        areas = shapely.polygons(triangles[:, :, :2])
        valid = shapely.area(areas) > 1e-10
        self.triangles = triangles[valid]
        self.index = shapely.STRtree(areas[valid])

    def coverage(self, scope):
        hits = self.index.query(scope, "intersects")
        return shapely.union_all(
            shapely.intersection(scope, self.index.geometries[hits])
        )

    def contact(self, edge):
        hits = self.index.query(edge, "intersects")
        if not 0 < len(hits) <= MAX_ROAD_CONTACTS:
            return None
        pieces = shapely.intersection(edge, self.index.geometries[hits])
        if shapely.union_all(pieces).length < edge.length - 1e-6:
            return None
        a, b = np.asarray(edge.coords)
        delta = b - a
        t = (shapely.get_coordinates(pieces) - a) @ delta / (delta @ delta)
        t = np.sort(np.r_[0, np.clip(t, 0, 1), 1])
        t = np.r_[t[(t < 1 - 1e-8) & (np.diff(t, prepend=-1) > 1e-8)], 1]
        xy = a + t[:, None] * delta
        samples, triangles = self.index.query(
            shapely.points(xy), "dwithin", distance=1e-7
        )
        z = height_on_triangles(xy[samples, None, :], self.triangles[triangles])[:, 0]
        lo, hi = np.full(len(xy), np.inf), np.full(len(xy), -np.inf)
        np.minimum.at(lo, samples, z)
        np.maximum.at(hi, samples, z)
        if not np.isfinite(hi).all() or np.any(hi - lo > 1e-5):
            return None
        return xy, hi


def _reachable(edges, origin):
    reached = {origin}
    pending = deque([origin])
    while pending:
        for node in sorted(edges[pending.popleft()] - reached, key=lambda n: n.point):
            reached.add(node)
            pending.append(node)
            if len(reached) == MAX_NETWORK_NODES:
                return reached
    return reached


def _ground_connections(graph):
    outgoing, incoming = defaultdict(set), defaultdict(set)
    for a, b in graph.connections("motor"):
        if a.domain == b.domain == GROUND_ROUTE:
            outgoing[a].add(b)
            incoming[b].add(a)
    return outgoing, incoming


def _service_sites(graph, routes, forms, excluded, placed):
    ramps = [
        (geometry, tags["id"])
        for geometry, tags in routes
        if id(geometry) not in placed
        and tags.get("class") == "service"
        and tags.get("brunnel") == "bridge"
        and tags.get("service") != "parking_aisle"
        and tags.get("hgv") not in {"yes", "designated"}
        and tags.get("id") is not None
        and geometry.geom_type == "LineString"
    ]
    if not ramps:
        return
    footprints = shapely.STRtree([form.polygon for form in forms])
    portals = defaultdict(list)
    for port in graph.portals:
        if "motor" in port.enter_modes or "motor" in port.exit_modes:
            portals[port.structure].append(port)
    incidence = Counter(
        node
        for path in graph.paths
        for node in set(path.nodes)
        if node.domain != GROUND_ROUTE
    )
    bridge_paths = defaultdict(list)
    for path in graph.paths:
        if path.attributes.kind == "service" and path.attributes.domain[2] == "bridge":
            bridge_paths[path.source[1]].append(path)
    for geometry, way in sorted(ramps, key=lambda row: (row[1], row[0].bounds)):
        if len(bridge_paths.get(way, ())) != 1:
            continue
        path = bridge_paths[way][0]
        if path.attributes.directions != (1, -1) or any(
            incidence[node] != 1 for node in path.nodes
        ):
            continue
        ends = (path.nodes[0], path.nodes[-1])
        mouths = [
            (i, port) for i, node in enumerate(ends) for port in portals.get(node, ())
        ]
        if len(mouths) != 1 or any(node in portals for node in path.nodes[1:-1]):
            continue
        i, port = mouths[0]
        if "motor" not in port.enter_modes or "motor" not in port.exit_modes:
            continue
        endpoint = -1 if i == 0 else 0
        terminal = shapely.get_point(geometry, endpoint)
        hosts = footprints.query(terminal, "within")
        if len(hosts) != 1:
            continue
        form = forms[hosts[0]]
        if (
            form.polygon in excluded
            or not form.foundation
            or form.passages
            or form.station is not None
            or form.polygon.intersection(geometry).geom_type != "LineString"
        ):
            continue
        hit = geometry.intersection(form.polygon.boundary)
        if hit.geom_type == "Point" and not hit.is_empty:
            yield way, geometry, port.ground, form, hit


def _ground_segments(graph, project, origin, hit, connections):
    outgoing, incoming = connections
    accessible = _reachable(outgoing, origin) & _reachable(incoming, origin)
    rows = []
    for path in graph.paths:
        if path.attributes.domain != GROUND_ROUTE or path.attributes.directions != (
            1,
            -1,
        ):
            continue
        tags = dict(path.attributes.tags)
        width = at_grade_width(tags)
        if (
            not width
            or tags.get("access") in NON_PUBLIC
            or "motor" not in path.attributes.public_modes
        ):
            continue
        for a, b in pairwise(path.nodes):
            if a not in accessible or b not in accessible:
                continue
            xy = project(*np.asarray([geography(a.point), geography(b.point)]).T)
            axis = shapely.LineString(xy)
            if axis.length > DRIVEWAY_MOUTH_M + 2 and axis.dwithin(
                hit, MAX_ACCESS_REACH_M
            ):
                rows.append((axis.distance(hit), path.source[1], axis, width))
    return sorted(rows, key=lambda row: (row[0], row[1], row[2].bounds))[:8]


def _wall(form, hit):
    key = np.asarray(hit.coords)[0]
    for a, b in pairwise(
        np.asarray(shapely.orient_polygons(form.polygon).exterior.coords)
    ):
        edge = shapely.LineString([a, b])
        if edge.length >= BAY_WIDTH_M + 2 and edge.dwithin(hit, 1e-7):
            along = (b - a) / edge.length
            outward = along[::-1] * [1, -1]
            shift = (key - a) @ along
            half = BAY_WIDTH_M / 2
            for offset in (0, -2, 2, -4, 4, -8, 8, -12, 12, -16, 16, -20, 20):
                station = shift + offset
                if half + 1 <= station <= edge.length - half - 1:
                    portal = a + (station + np.array([-half, half]))[:, None] * along
                    bay = shapely.Polygon(
                        np.r_[portal, portal[::-1] - outward * BAY_DEPTH_M]
                    )
                    if form.polygon.buffer(1e-7).covers(bay):
                        yield portal, bay, outward


def _pavement(contact, portal, floor, terrain):
    xy, z = contact
    points = np.r_[xy, portal]
    outline = shapely.Polygon(np.r_[xy, portal[::-1]])
    faces = shapely.get_coordinates(
        shapely.orient_polygons(shapely.constrained_delaunay_triangles(outline))
    ).reshape(-1, 4, 2)[:, :3]
    _, remap = np.unique(
        np.r_[points, faces.reshape(-1, 2)], axis=0, return_inverse=True
    )
    if len(np.unique(remap)) != len(points):
        return None
    triangles = np.argsort(remap[: len(points)])[remap[len(points) :]].reshape(-1, 3)
    heights = np.r_[z, floor, floor]
    slopes = np.linalg.norm(_face_gradients(points, triangles, heights), axis=1)
    natural = terrain(points[len(xy) :])
    if (
        not len(slopes)
        or not np.isfinite(natural).all()
        or np.max(slopes) > GRADE_LIMITS["service"]
        or np.max(abs(floor - natural)) > MAX_RETAINED_EDGE_M
    ):
        return None
    return Mesh(np.c_[points, heights], triangles)


def _fit_site(site, segments, road, ground, extent, occupied, road_area):
    way, geometry, _, form, hit = site
    best = None
    best_score = (np.inf, np.inf)
    for portal, bay, outward in _wall(form, hit):
        centre = portal.mean(axis=0)
        for _, feeder, axis, width in segments:
            forward = np.diff(np.asarray(axis.coords), axis=0)[0] / axis.length
            side = forward[::-1] * [1, -1]
            if (centre - np.asarray(axis.coords)[0]) @ side < 0:
                side = -side
            cross = portal[1] - portal[0]
            if forward @ cross < 0:
                forward = -forward
            if forward @ cross < 0.9 * BAY_WIDTH_M:
                continue
            t = axis.project(shapely.Point(centre))
            for offset in (0, -2, 2, -4, 4, -6, 6, -8, 8):
                station = t + offset
                if (
                    not DRIVEWAY_MOUTH_M / 2 + 1
                    < station
                    < axis.length - DRIVEWAY_MOUTH_M / 2 - 1
                ):
                    continue
                throat = np.asarray(axis.interpolate(station).coords)[0] + side * (
                    width / 2 - JOIN_INSET_M
                )
                delta = throat - centre
                length = np.linalg.norm(delta)
                if (
                    not BAY_WIDTH_M <= length <= MAX_ACCESS_REACH_M
                    or delta @ outward < 0.8 * length
                ):
                    continue
                edge = shapely.LineString(
                    throat + np.array([-0.5, 0.5])[:, None] * DRIVEWAY_MOUTH_M * forward
                )
                frontage = portal + (
                    np.array([-1, 1])[:, None] * APRON_FLARE_M / BAY_WIDTH_M * cross
                )
                landing = frontage + APRON_DEPTH_M * outward
                if (throat - landing.mean(axis=0)) @ outward < 3.0:
                    continue
                approach = shapely.Polygon(
                    [*edge.coords, landing[1], frontage[1], frontage[0], landing[0]]
                )
                site_area = approach.union(bay) if approach.is_valid else approach
                if (
                    not approach.is_valid
                    or not extent.covers(site_area)
                    or occupied.intersection(site_area).area > 1e-6
                    or form.polygon.intersection(approach).area > 1e-6
                    or road_area.intersection(approach)
                    .difference(edge.buffer(2 * JOIN_INSET_M))
                    .area
                    > 1e-6
                ):
                    continue
                contact = road.contact(edge)
                if contact is None:
                    continue
                parking = shapely.Polygon(np.r_[landing, frontage[::-1]]).union(bay)
                maneuver = service_maneuver(
                    axis, width, portal, throat, road_area, approach, bay, parking
                )
                if maneuver is None:
                    continue
                samples, elevations = contact
                distances = np.linalg.norm(np.diff(samples, axis=0), axis=1)
                mean = np.average(
                    (elevations[:-1] + elevations[1:]) / 2, weights=distances
                )
                parking_xy = np.asarray(parking.exterior.coords)[:-1]
                parking_ground = ground(parking_xy)
                if not np.isfinite(parking_ground).all():
                    continue
                for lift in (0, 0.15, 0.30, -0.15, 0.45, -0.3, 0.60):
                    floor = float(mean + lift)
                    if (
                        not form.bottom <= floor
                        or floor + BAY_HEADROOM_M + 0.3 > form.top
                    ):
                        continue
                    pavement = _pavement(contact, landing, floor, ground)
                    if pavement is None:
                        continue
                    area_z = ground(pavement.vertices[:, :2])
                    displacement = np.max(
                        np.abs(
                            np.r_[
                                pavement.vertices[:, 2] - area_z, floor - parking_ground
                            ]
                        )
                    )
                    score = round(float(displacement), 3), round(float(length), 3)
                    if (
                        not np.isfinite(displacement)
                        or displacement > MAX_RETAINED_EDGE_M
                        or score >= best_score
                    ):
                        continue
                    best_score = score
                    best = ServiceAccess(
                        way,
                        geometry,
                        feeder,
                        form.polygon,
                        approach,
                        bay,
                        edge,
                        shapely.LineString(portal),
                        landing,
                        frontage,
                        parking,
                        floor,
                        pavement,
                        maneuver,
                    )
    return best


def plan_service_access(
    source, extent, routes, forms, excluded, placed, meshes, road_area, obstacles
):
    graph = getattr(source, "transport_graph", None)
    if graph is None or not forms or not len(meshes.get("road", ((), ()))[1]):
        return ()
    road = connections = None
    protected_surfaces = ()
    plans = []
    for site in _service_sites(graph, routes, forms, excluded, placed):
        _, _, origin, form, hit = site
        if connections is None:
            connections = _ground_connections(graph)
        segments = _ground_segments(graph, source.metric, origin, hit, connections)
        if not segments:
            continue
        if road is None:
            road = PavementSurface(meshes["road"])
            protected_surfaces = tuple(
                PavementSurface(meshes[name])
                for name in PROTECTED_SURFACES
                if name in meshes and len(meshes[name][1])
            )
        scope = hit.buffer(2 * MAX_ACCESS_REACH_M, quad_segs=2)
        occupied = shapely.union_all(
            [
                *(
                    g.intersection(scope)
                    for g in obstacles
                    if g != form.polygon and scope.intersects(g)
                ),
                *(
                    other.polygon
                    for other in forms
                    if other is not form and scope.intersects(other.polygon)
                ),
                *(plan.approach.union(plan.bay) for plan in plans),
                *(surface.coverage(scope) for surface in protected_surfaces),
            ]
        )
        plan = _fit_site(
            site,
            segments,
            road,
            getattr(source, "coarse_height", source.height),
            extent,
            occupied,
            road.coverage(scope).intersection(road_area),
        )
        if plan is not None:
            plans.append(plan)
    return tuple(plans)


def _retaining_edges(meshes, points, faces, plan):
    mouth = np.asarray(plan.mouth.coords)
    portal = plan.frontage
    heights = plan.pavement.vertices[:-2, 2][[0, -1]]
    edges = points[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
    for start, mid, stop, z0 in zip(mouth, plan.landing, portal, heights, strict=True):
        for (a, za), (b, zb) in pairwise(
            ((start, z0), (mid, plan.floor_m), (stop, plan.floor_m))
        ):
            matches = boundary_edges(edges, shapely.LineString([a, b]))
            delta = b - a
            station = np.clip((matches[:, :, :2] - a) @ delta / (delta @ delta), 0, 1)
            vertical_faces(meshes, "retaining wall", matches, za + station * (zb - za))


def draw_service_access(meshes, plans):
    cuts = {i: plan.approach.union(plan.bay) for i, plan in enumerate(plans, 1)}
    for material in ("road", *SOIL_MATERIALS):
        if material not in meshes or not len(meshes[material][1]):
            continue
        vertices, triangles = map(np.asarray, meshes.pop(material))
        for label, points, faces in partition_triangles(
            vertices,
            triangles,
            np.zeros(len(triangles), dtype=int),
            range(len(plans) + 1),
            cuts,
        ):
            if label == 0:
                used, mapped = np.unique(faces, return_inverse=True)
                meshes.add(material, points[used], mapped.reshape(-1, 3))
            elif material != "road" and len(faces):
                _retaining_edges(meshes, points, faces, plans[label - 1])
    for plan in plans:
        meshes.add("road", plan.pavement.vertices, plan.pavement.triangles)
        add_polygon_cap(meshes, "road", plan.parking, lambda xy, z=plan.floor_m: z)
        ceiling = plan.floor_m + BAY_HEADROOM_M
        add_polygon_cap(
            meshes, CONCRETE, plan.bay, lambda xy, z=ceiling: z, underside=True
        )
        walls = np.asarray(plan.bay.exterior.coords)
        edges = np.stack((walls[1:-1], walls[2:]), axis=1)
        if draw_loading_gate(
            meshes, plan.building, plan.bay, plan.floor_m, BAY_HEADROOM_M, CONCRETE
        ):
            edges = edges[[0, 2]]
        vertical_faces(
            meshes,
            CONCRETE,
            np.dstack((edges, np.full(edges.shape[:2], plan.floor_m))),
            ceiling,
        )
        lintel = plan.portal.buffer(
            PORTAL_PROJECTION_M, cap_style="square", join_style="mitre"
        )
        slab(
            meshes,
            CONCRETE,
            lintel,
            lambda xy, z=ceiling + LINTEL_DEPTH_M: np.full(len(xy), z),
            LINTEL_DEPTH_M,
        )


def service_opening_bands(plans, a, b):
    edge = shapely.LineString([a, b])
    if edge.length <= 1e-8:
        return None
    frame = (b - a) / edge.length
    bands = []
    for plan in plans:
        if not edge.buffer(1e-6).covers(plan.portal):
            continue
        lo, hi = sorted((np.asarray(plan.portal.coords) - a) @ frame)
        bands.append(
            shapely.box(
                lo - PORTAL_PROJECTION_M,
                plan.floor_m,
                hi + PORTAL_PROJECTION_M,
                plan.floor_m + BAY_HEADROOM_M + LINTEL_DEPTH_M,
            )
        )
    return shapely.union_all(bands) if bands else None
