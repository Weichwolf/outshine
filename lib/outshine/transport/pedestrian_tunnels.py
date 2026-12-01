"""Connect mapped outdoor foot tunnels to their surface paths."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    at_grade_width,
    path_material,
    route_area,
    terrain_triangles,
)

from .bridge_passages import (
    GRADE_CHANGE_PER_M,
    Passage,
    PassageRoute,
    StairContact,
    floor_mesh,
    route_sections,
    solve_profiles,
)
from .bridges import edge_guards
from .elevated_rail import BALLAST_WIDTH
from .heights import _face_gradients
from .masonry_vaults import MasonryVault, fit_masonry_vault
from .passage_pavement import (
    MAXIMUM_GRADE,
    GroundSections,
    profile_triangles,
    profile_vertices,
    sample_profile,
)
from .road_tunnels import (
    LINING_DEPTH,
    TerrainTunnel,
    draw_terrain_tunnel,
    fit_tunnel,
    road_sources,
    wall_panels,
)
from .route_graph import NON_PUBLIC
from .route_tiles import geography
from .stair_guards import draw_guard_run
from .stairs import fit_stairway
from .tunnel_pair_layout import approach_lengths, tunnel_routes

HEADROOM = 2.4
WIDTH = ROAD_WIDTH["path"]
LANDING_REACH = 1.2
LANDING_MAX_GRADE = 0.12
SEARCH_REACH = 18.0
BRIDGE_SEARCH_REACH = 32.0
SEAM_TOLERANCE = 4e-6


@dataclass(frozen=True, slots=True)
class WalkBridgeCover:
    upper: shapely.LineString
    lower: shapely.LineString
    footprint: shapely.Polygon
    ends: tuple[shapely.LineString, shapely.LineString]
    material: str
    way_id: int | None = None
    land_paths: tuple[shapely.LineString, ...] = ()


@dataclass(frozen=True, slots=True)
class PedestrianTunnel:
    bore: TerrainTunnel
    openings: shapely.Geometry
    stairs: tuple
    landings: tuple
    guard_exclusion: shapely.Geometry
    bridge: WalkBridgeCover | None = None
    vault: MasonryVault | None = None
    ramps: tuple[Passage, ...] = ()


def _walk_layers(features, extent):
    ground, lower, upper = defaultdict(dict), {}, {}
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "path", "pedestrian"}
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or tags.get("indoor")
            or tags.get("level") is not None
        ):
            continue
        level, role = tags.get("layer", 0), tags.get("brunnel")
        for line in shapely.get_parts(geometry):
            if line.geom_type != "LineString" or line.is_empty or line.is_closed:
                continue
            key = shapely.normalize(line)
            if role == "bridge" and level >= 0 and extent.covers(line):
                upper[key] = path_material(tags), tags.get("id")
            elif not role and level == -1 and extent.covers(line):
                lower[key] = any(
                    tags.get(mode) in {1, "yes", "designated"}
                    for mode in ("wheelchair", "bicycle", "horse")
                )
            elif not role and level == 0:
                ground[line.coords[0]][key] = line
                ground[line.coords[-1]][key] = shapely.reverse(line)
    return ground, lower, upper


def _walk_approaches(axis, ground):
    branches = [
        ground.get(endpoint, {}) for endpoint in (axis.coords[0], axis.coords[-1])
    ]
    if any(len(lines) != 1 for lines in branches):
        return ()
    a, b = (next(iter(lines.values())) for lines in branches)
    return (a, b) if not a.equals(b) else ()


def _layered_paths(features, extent, graph, project):
    ground, lower, upper = _walk_layers(features, extent)
    if not lower or not upper:
        return
    portals = defaultdict(set)
    for portal in graph.portals:
        _, layer, role, _, _ = portal.structure.domain
        if (role == "bridge" or (layer == -1 and not role)) and (
            "walk" in portal.enter_modes and "walk" in portal.exit_modes
        ):
            lon, lat = geography(portal.structure.point)
            xy = project(np.asarray([lon]), np.asarray([lat]))[0]
            portals[role].add(tuple(np.round(xy, 6)))

    def connected(axis, role):
        return all(
            tuple(np.round(end, 6)) in portals[role]
            for end in (axis.coords[0], axis.coords[-1])
        )

    bridges = shapely.STRtree(list(upper))
    for axis, step_free in lower.items():
        if not connected(axis, ""):
            continue
        hits = bridges.query(axis, "crosses")
        if len(hits) != 1:
            continue
        bridge = bridges.geometries[hits[0]]
        approaches = _walk_approaches(axis, ground)
        if not approaches or not connected(bridge, "bridge"):
            continue
        layout = route_sections(bridge, WIDTH, spread_miters=True)
        if layout is None:
            continue
        _, sections, _, footprint = layout
        cover = WalkBridgeCover(
            bridge,
            axis,
            footprint,
            (shapely.LineString(sections[0]), shapely.LineString(sections[-1])),
            *upper[bridge],
            _walk_approaches(bridge, ground),
        )
        yield axis, approaches, cover, step_free


def _outside_bridge(line, footprint):
    buffered = footprint.buffer(WIDTH / 2 + 1e-4)
    if not buffered.covers(shapely.Point(line.coords[0])):
        return line, ()
    parts = [
        part
        for part in shapely.get_parts(line.difference(buffered))
        if part.geom_type == "LineString"
    ]
    if not parts:
        return None, ()
    first = min(
        line.project(shapely.Point(endpoint))
        for part in parts
        for endpoint in (part.coords[0], part.coords[-1])
    )
    if first > 2 * WIDTH:
        return None, ()
    return substring(line, first, line.length), tuple(substring(line, 0, first).coords)


def _paths(graph, project):
    portals = {
        item.structure: item
        for item in graph.portals
        if item.structure.domain[2] == "tunnel"
        and "walk" in item.enter_modes
        and "walk" in item.exit_modes
    }
    if not portals:
        return
    branches, bores = defaultdict(dict), defaultdict(list)
    ends = {(port.ground, port.ground_next) for port in portals.values()}
    position = lambda nodes: project(
        *np.asarray([geography(node.point) for node in nodes]).T
    )
    for path in graph.paths:
        info = path.attributes
        if (
            info.kind != "path"
            or "walk" not in info.modes_in(1)
            or "walk" not in info.modes_in(-1)
        ):
            continue
        tags = dict(info.tags)
        if info.domain[2] == "tunnel":
            if tags.get("subclass") in {"footway", "path"} and tags.get(
                "wheelchair"
            ) not in {1, "yes", "designated"}:
                bores[info.domain].append(shapely.LineString(position(path.nodes)))
            continue
        if info.domain[1:] != (0, "", "", False) or tags.get("subclass") == "steps":
            continue
        for nodes in (path.nodes, path.nodes[::-1]):
            for i, (point, peer) in enumerate(pairwise(nodes)):
                key = point, peer.point
                if key in ends:
                    approach = shapely.LineString(position(nodes[i:]))
                    branches[key][approach.wkb] = approach
    contacts = {}
    for node, port in portals.items():
        choices = branches[port.ground, port.ground_next]
        if len(choices) == 1:
            contacts[node.domain, tuple(position((node,))[0])] = next(
                iter(choices.values())
            )
    for domain, lines in bores.items():
        segments = sorted(
            {shapely.normalize(line) for line in lines}, key=lambda line: line.wkb
        )
        merged = shapely.line_merge(shapely.MultiLineString(segments))
        for axis in shapely.get_parts(merged):
            if axis.geom_type != "LineString" or axis.is_closed:
                continue
            start = contacts.get((domain, axis.coords[0]))
            end = contacts.get((domain, axis.coords[-1]))
            if start is not None and end is not None:
                yield axis, start, end, domain[1] or -1


def _upper_crossings(features, buildings, extent):
    shapes = list(buildings)
    for layer, geometry, tags in features:
        if layer != "transportation" or tags.get("layer") or tags.get("brunnel"):
            continue
        kind = tags.get("class")
        width = BALLAST_WIDTH if kind in {"rail", "transit"} else at_grade_width(tags)
        if kind != "path" and width and geometry.intersects(extent):
            shapes.append(route_area(geometry.intersection(extent), width))
    return shapely.union_all(shapes)


def _flight(line, start, end, floor, ground, descending):
    outer, inner = (start, end) if descending else (end, start)
    join = outer + LANDING_REACH if descending else outer - LANDING_REACH
    flight_line = substring(line, join, inner)
    landing_line = substring(line, outer, join)
    if flight_line.geom_type != "LineString" or landing_line.geom_type != "LineString":
        return None
    top = float(ground.heights(np.asarray([flight_line.coords[0]]))[0])
    if top <= floor + 0.10:
        return None
    profile = lambda xy: np.interp(
        shapely.line_locate_point(flight_line, shapely.points(xy)),
        [0.0, flight_line.length],
        [top, floor],
    )
    flight = fit_stairway(flight_line, WIDTH, profile)
    layout = route_sections(landing_line, WIDTH, spread_miters=True)
    if flight is None or layout is None:
        return None
    station, sections, _, footprint = layout
    edge = shapely.LineString(sections[-1])
    if (
        edge.hausdorff_distance(shapely.LineString(flight.ports[0].edge))
        > SEAM_TOLERANCE
    ):
        return None
    pavement = sample_profile(
        SimpleNamespace(station=station, sections=sections, stair_contacts=()), ground
    )
    prior = ground.heights(pavement.points).reshape(len(station), -1)
    blend = (station / station[-1])[:, None]
    z = prior + blend * (top - prior[-1])
    gradient = _face_gradients(pavement.points, pavement.triangles, z.ravel())
    if footprint.intersection(flight.footprint).area > 1e-6 or np.any(
        np.linalg.norm(gradient, axis=1) > LANDING_MAX_GRADE
    ):
        return None
    landing = Mesh(np.c_[pavement.points, z.ravel()], pavement.triangles[:, ::-1])
    return flight, landing, footprint


def _ramp(line, outer, inner, floor, ground):
    axis = substring(line, outer, inner)
    if axis.geom_type != "LineString":
        return None
    if abs(float(ground.heights(np.array([axis.coords[0]]))[0]) - floor) > (
        MAXIMUM_GRADE * axis.length
    ):
        return None
    layout = route_sections(axis, WIDTH, spread_miters=True)
    if layout is None:
        return None
    station, sections, _, footprint = layout
    if len(station) < 3:
        return None
    mouth = shapely.LineString(sections[-1])
    flat = StairContact(1, np.arange(len(station) - 2, len(station)), floor, mouth)
    route = PassageRoute(
        axis,
        station,
        sections,
        footprint,
        (),
        np.full(len(station), -np.inf),
        "sidewalk",
        (flat,),
    )
    profile = sample_profile(route, ground)
    fit = solve_profiles([route], [profile], (), ())
    return floor_mesh(route, fit[0][0], profile) if fit is not None else None


def _fit(line, domain, protected, occupied, index, ground):
    layout = route_sections(line, WIDTH, spread_miters=True)
    if layout is None:
        return None
    station, sections, cells, footprint = layout
    if not domain.covers(footprint) or footprint.intersects(occupied):
        return None
    crossing = np.flatnonzero(shapely.intersects(cells, protected))
    if not len(crossing):
        return None
    start, stop = crossing[[0, -1]]
    stop += 1
    if station[start] <= LANDING_REACH or station[-1] - station[stop] <= LANDING_REACH:
        return None
    roof = shapely.union_all(cells[start:stop], grid_size=1e-6)
    nearby = index.geometries[index.query(roof, "intersects")]
    points = shapely.get_coordinates(shapely.intersection(roof, nearby))
    if not len(points):
        return None
    floor = float(ground.heights(points).min() - HEADROOM - LINING_DEPTH)
    stairs, landings, ramps, cuts = [], [], [], []
    for outer, inner in ((0, start), (-1, stop)):
        mouth = shapely.LineString(sections[inner])
        a, b = station[outer], station[inner]
        ramp = _ramp(line, a, b, floor, ground)
        if (
            ramp is not None
            and ramp.route.stair_contacts[0].opening.hausdorff_distance(mouth)
            <= SEAM_TOLERANCE
        ):
            ramps.append(ramp)
            cuts.append(ramp.footprint)
            continue
        flight = _flight(line, min(a, b), max(a, b), floor, ground, outer == 0)
        if flight is None:
            return None
        stair, landing, apron = flight
        if (
            shapely.LineString(stair.ports[-1].edge).hausdorff_distance(mouth)
            > SEAM_TOLERANCE
        ):
            return None
        stairs.append(stair)
        landings.append(landing)
        cuts.extend((stair.footprint, apron))
    cuts = shapely.union_all(cuts, grid_size=1e-6)
    if cuts.intersects(occupied) or cuts.intersection(protected).area > 1e-6:
        return None
    if cuts.intersection(roof).area > 1e-6:
        return None
    centres = profile_vertices(sections[start : stop + 1])
    surface = np.concatenate((centres, np.full((*centres.shape[:2], 1), floor)), axis=2)
    bore = TerrainTunnel(
        roof,
        shapely.Polygon(),
        surface,
        profile_triangles(len(centres)),
        (0, len(centres) - 1),
        HEADROOM,
    )
    guard_exclusion = protected.buffer(0.24).intersection(cuts.buffer(0.25))
    return PedestrianTunnel(
        bore, cuts, tuple(stairs), tuple(landings), guard_exclusion, ramps=tuple(ramps)
    )


def _road_companions(features):
    roads, _, _ = road_sources(features)
    by_layer = defaultdict(list)
    for (kind, level), parts in sorted(roads.items()):
        lines = sorted(parts, key=lambda line: line.wkb)
        merged = shapely.line_merge(shapely.MultiLineString(lines))
        reach = (ROAD_WIDTH[kind] + WIDTH) / 2 + WIDTH
        for axis in shapely.get_parts(merged):
            by_layer[level].append((axis, reach))
    return by_layer


def _follows_road(bore, roads):
    ends = np.asarray(bore.coords)[[0, -1]]
    for road, reach in roads:
        if abs(road.length - bore.length) > 2 * reach:
            continue
        own = np.asarray(road.coords)[[0, -1]]
        gap = min(
            np.linalg.norm(ends - own, axis=1).max(),
            np.linalg.norm(ends - own[::-1], axis=1).max(),
        )
        if gap <= reach and road.buffer(reach).covers(bore):
            return True
    return False


def _ramped_bore(
    bore, start, end, domain, protected, occupied, terrain, ground, height, lattice
):
    reach = (HEADROOM + LINING_DEPTH) / MAXIMUM_GRADE
    reach += 2 * MAXIMUM_GRADE / GRADE_CHANGE_PER_M
    limits = [
        approach_lengths(path, WIDTH, reach, protected, domain) for path in (start, end)
    ]
    if not all(len(lengths) for lengths in limits):
        return None
    routes = tunnel_routes(bore, [[lengths[-1]] for lengths in limits], start, end)
    ((route, stations),) = routes
    tunnel = fit_tunnel(
        route,
        WIDTH,
        stations,
        domain,
        protected,
        occupied,
        terrain,
        ground,
        height,
        lattice,
        None,
        clearance=(HEADROOM, HEADROOM),
    )
    if tunnel is None:
        return None
    return PedestrianTunnel(tunnel, tunnel.openings, (), (), shapely.Polygon())


def _layered_passage(axis, approaches, bridge, step_free, context, profile):
    domain, protected, occupied, terrain, ground, height, lattice = context
    if profile is not None:
        vault = fit_masonry_vault(
            bridge,
            approaches,
            profile,
            WIDTH,
            ground,
            domain,
            occupied.union(protected),
        )
        if vault is not None:
            points = vault.floor.vertices.reshape(2, 2, 3)
            bore = TerrainTunnel(
                vault.footprint,
                shapely.Polygon(),
                points,
                vault.floor.triangles[:, ::-1],
                (0, 1),
                profile.crown_m,
            )
            return PedestrianTunnel(
                bore, vault.openings, (), (), shapely.Polygon(), bridge, vault
            )
    (start, a), (end, b) = (
        _outside_bridge(side, bridge.footprint) for side in approaches
    )
    if start is None or end is None or bridge.footprint.intersects(occupied):
        return None
    extended = shapely.LineString([*a[:0:-1], *axis.coords, *b[1:]])
    protected = protected.union(bridge.footprint)
    if step_free:
        fitted = _ramped_bore(
            extended,
            start,
            end,
            domain,
            protected,
            occupied,
            terrain,
            ground,
            height,
            lattice,
        )
        return None if fitted is None else replace(fitted, bridge=bridge)
    lengths = [
        approach_lengths(path, WIDTH, BRIDGE_SEARCH_REACH, protected, domain)
        for path in (start, end)
    ]
    for line, _ in tunnel_routes(extended, lengths, start, end):
        fitted = _fit(line, domain, protected, occupied, terrain, ground)
        if fitted is not None:
            return replace(fitted, bridge=bridge)
    return None


def plan_pedestrian_tunnels(
    graph,
    project,
    features,
    domain,
    buildings,
    occupied,
    vertices,
    quads,
    height,
    *,
    vaults=None,
):
    paths = tuple(_paths(graph, project))
    layered = tuple(_layered_paths(features, domain, graph, project))
    if not paths and not layered:
        return ()
    protected = _upper_crossings(features, buildings, domain)
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
    ground = GroundSections(vertices, quads, height, ())
    roads = _road_companions(features)
    tunnels = []
    for bore, start, end, level in paths:
        if _follows_road(bore, roads[level]):
            ramped = _ramped_bore(
                bore,
                start,
                end,
                domain,
                protected,
                occupied,
                terrain,
                ground,
                height,
                (vertices, faces),
            )
            if ramped is not None:
                tunnels.append(ramped)
                occupied = occupied.union(ramped.bore.footprint)
                continue
        lengths = [
            approach_lengths(path, WIDTH, SEARCH_REACH, protected, domain)
            for path in (start, end)
        ]
        for line, _ in tunnel_routes(bore, lengths, start, end):
            tunnel = _fit(line, domain, protected, occupied, terrain, ground)
            if tunnel is not None:
                tunnels.append(tunnel)
                occupied = occupied.union(tunnel.bore.footprint).union(tunnel.openings)
                break
    for axis, approaches, bridge, step_free in layered:
        context = (
            domain,
            protected,
            occupied,
            terrain,
            ground,
            height,
            (vertices, faces),
        )
        fitted = _layered_passage(
            axis,
            approaches,
            bridge,
            step_free,
            context,
            (vaults or {}).get(bridge.way_id),
        )
        if fitted is not None:
            tunnels.append(fitted)
            occupied = shapely.union_all(
                [occupied, bridge.footprint, fitted.bore.footprint, fitted.openings]
            )
    return tuple(tunnels)


def draw_pedestrian_tunnel(meshes, tunnel, height, *, bank_height=None):
    if (vault := tunnel.vault) is not None:
        paths = (vault.floor, vault.roof, *(a.surface.mesh for a in vault.approaches))
        for mesh in paths:
            meshes.add(tunnel.bridge.material, mesh.vertices, mesh.triangles)
        for material, mesh in vault.shell:
            meshes.add(material, mesh.vertices, mesh.triangles)
        bank = height if bank_height is None else bank_height
        for approach in vault.approaches:
            points = approach.surface.mesh.vertices.reshape(-1, 3, 3)
            adjacent = np.arange(len(points) - 1)[:, None] + [0, 1]
            for side in (0, -1):
                low = points[adjacent, side]
                high = low.copy()
                high[..., 2] = bank(low[..., :2].reshape(-1, 2)).reshape(-1, 2)
                wall_panels(meshes, low, high, reverse=side == 0)
        return
    draw_terrain_tunnel(meshes, tunnel.bore, height, floor_material="sidewalk")
    for ramp in tunnel.ramps:
        surface = ramp.surface.mesh
        meshes.add("sidewalk", surface.vertices, surface.triangles[:, ::-1])
        grid = surface.vertices.reshape(len(ramp.route.station), -1, 3)
        for i, edge in enumerate((grid[:, 0], grid[:, -1])):
            xy = edge[:, :2]
            ground = np.c_[xy, height(xy)]
            pairs = np.arange(len(edge) - 1)[:, None] + [0, 1]
            wall_panels(meshes, edge[pairs], ground[pairs], reverse=i == 0)
            _edge_guards(
                meshes,
                xy,
                ground[:, 2],
                edge[:, 2],
                grid[:, -1 if i == 0 else 0, :2] - xy,
                tunnel.guard_exclusion,
            )
    if tunnel.bridge is not None:
        bridge = tunnel.bridge
        edge_guards(
            meshes,
            shapely.orient_polygons(bridge.footprint),
            SimpleNamespace(height=height),
            bridge.ends,
            all_edges=True,
        )
    for stair, landing in zip(tunnel.stairs, tunnel.landings, strict=True):
        meshes.add("sidewalk", landing.vertices, landing.triangles)
        xy = stair.sections
        corners = np.concatenate((xy[:-1], xy[1:, ::-1]), axis=1)
        treads = np.concatenate(
            (
                corners,
                np.broadcast_to(stair.heights[:, None, None], (*corners.shape[:2], 1)),
            ),
            axis=2,
        )
        faces = (
            4 * np.arange(len(treads))[:, None, None] + [[0, 2, 1], [0, 3, 2]]
        ).reshape(-1, 3)
        meshes.add("sidewalk", treads.reshape(-1, 3), faces)
        ends = xy[1:-1]
        low = np.concatenate(
            (
                ends,
                np.broadcast_to(stair.heights[:-1, None, None], (*ends.shape[:2], 1)),
            ),
            axis=2,
        )
        high = low.copy()
        high[:, :, 2] = stair.heights[1:, None]
        wall_panels(meshes, low, high)
        for side, index in enumerate(([0, 3], [1, 2])):
            low = treads[:, index]
            high = low.copy()
            high[:, :, 2] = height(low[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
            wall_panels(meshes, low, high, reverse=side == 0)
        _rim_guards(meshes, stair, height, tunnel.guard_exclusion)


def _rim_guards(meshes, stair, height, protected):
    low = np.r_[
        stair.heights[0],
        np.minimum(stair.heights[:-1], stair.heights[1:]),
        stair.heights[-1],
    ]
    for i in range(2):
        edge = stair.sections[:, i]
        _edge_guards(
            meshes, edge, height(edge), low, stair.sections[:, 1 - i] - edge, protected
        )


def _edge_guards(meshes, edge, z, low, inside, protected):
    drop = z - low
    segments = shapely.linestrings(np.stack((edge[:-1], edge[1:]), axis=1))
    guarded = (np.minimum(drop[:-1], drop[1:]) >= 0.55) & ~shapely.intersects(
        segments, protected
    )
    if not guarded.any():
        return
    inside = inside / np.linalg.norm(inside, axis=1, keepdims=True)
    station = np.r_[0, shapely.length(segments).cumsum()]
    starts = np.flatnonzero(guarded & ~np.r_[False, guarded[:-1]])
    stops = np.flatnonzero(guarded & ~np.r_[guarded[1:], False]) + 1
    for start, stop in zip(starts, stops, strict=True):
        draw_guard_run(
            meshes, station[start : stop + 1], np.c_[edge, z], inside, station
        )
