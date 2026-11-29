"""Fit mapped rail bores together with their attached ballast formations."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import terrain_triangles

from .passage_pavement import GroundSections
from .rail_approaches import MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_hardware import bake_rail_sleepers, build_rail_hardware
from .road_tunnels import (
    TerrainTunnel,
    covered_ground,
    draw_terrain_tunnel,
    fit_floor,
    floor_constraints,
    prepare_tunnel,
    tunnel_surface,
)
from .route_tiles import geography
from .tunnel_pair_height import fit_shared_terrain
from .tunnel_pair_layout import tunnel_routes, upper_routes

RAIL_BORE_WIDTH_M = 3.85
RAIL_BORE_CLEARANCE_M = 4.70
CONTACT_TOLERANCE_M = 4e-6
AREA_TOLERANCE_M2 = 1e-5


@dataclass(frozen=True, slots=True)
class RailTunnel:
    bore: TerrainTunnel
    hardware: tuple[tuple[str, np.ndarray, np.ndarray], ...]
    replaced_formations: frozenset[int]


@dataclass(frozen=True, slots=True)
class RailTie:
    formation: int
    elevation: float
    grade: float
    approach: shapely.LineString


def tunnel_alignments(graph, project, courses):
    portals = {
        portal.structure: (portal.ground, portal.ground_next)
        for portal in graph.portals
        if portal.structure.domain[2] == "tunnel"
        and portal.structure.domain[0] == "rail"
        and (portal.enter_modes or portal.exit_modes)
    }
    if not portals:
        return
    keys = set(portals.values())
    leads = defaultdict(set)
    for chain, _ in courses:
        for nodes in (chain, chain[::-1]):
            for i, (first, next_node) in enumerate(pairwise(nodes)):
                key = first, next_node.point
                if key in keys:
                    positions = np.asarray(
                        [geography(node.point) for node in nodes[i:]]
                    )
                    leads[key].add(shapely.LineString(project(*positions.T)))
    connections = defaultdict(set)
    tunnel_parts = defaultdict(set)
    for path in graph.paths:
        if (
            path.attributes.domain[0] != "rail"
            or path.attributes.domain[2] != "tunnel"
            or len(path.nodes) < 2
        ):
            continue
        positions = project(
            *np.asarray([geography(node.point) for node in path.nodes]).T
        )
        line = shapely.LineString(positions)
        if line.length <= CONTACT_TOLERANCE_M:
            continue
        domain = path.attributes.domain
        tunnel_parts[domain].add(shapely.normalize(line))
        for node, point in zip(
            (path.nodes[0], path.nodes[-1]), positions[[0, -1]], strict=True
        ):
            if node in portals:
                connections[domain, tuple(point)].update(leads[portals[node]])
    for domain, parts in sorted(tunnel_parts.items()):
        merged = shapely.line_merge(
            shapely.MultiLineString(sorted(parts, key=lambda x: x.wkb))
        )
        for axis in sorted(shapely.get_parts(merged), key=lambda x: x.wkb):
            if axis.is_ring or not axis.is_simple:
                continue
            ends = [
                connections[domain, point]
                for point in (axis.coords[0], axis.coords[-1])
            ]
            if all(len(end) == 1 for end in ends):
                yield axis, tuple(next(iter(end)) for end in ends)


def _matching_formation(lead, formations):
    choices = []
    start = np.asarray(lead.coords[0])
    for i, formation in enumerate(formations):
        points = formation.centreline
        direct = np.linalg.norm(points[0] - start)
        reverse = np.linalg.norm(points[-1] - start)
        if reverse < direct:
            points = points[::-1]
        if min(direct, reverse) > CONTACT_TOLERANCE_M:
            continue
        end = shapely.Point(points[-1])
        if not lead.dwithin(end, CONTACT_TOLERANCE_M):
            continue
        approach = substring(lead, 0, lead.project(end))
        if (
            shapely.LineString(points).hausdorff_distance(approach)
            > CONTACT_TOLERANCE_M
        ):
            continue
        tip = points[-2:]
        z = formation.surface.partition_heights(tip)
        if np.isfinite(z).all():
            grade = (z[1] - z[0]) / np.linalg.norm(tip[1] - tip[0])
            choices.append(
                RailTie(
                    i,
                    float(z[-1]),
                    float(np.clip(grade, -MAXIMUM_RAIL_GRADE, MAXIMUM_RAIL_GRADE)),
                    approach,
                )
            )
    return choices[0] if len(choices) == 1 else None


def _track_hardware(bore):
    count, width = bore.points.shape[:2]
    ends = bore.points[:, [0, -1]]
    centres = ends.mean(axis=1)[:, :2]
    hardware, _ = build_rail_hardware(centres, 0)
    if hardware is None:
        return None
    surface = SurfaceSampler(
        Mesh(bore.points.reshape(count * width, 3), bore.faces[:, ::-1]),
        xy_tolerance_m=3e-6,
        height_tolerance_m=4e-6,
    )
    products = []
    for material, mesh in (
        ("rail head", hardware.rails),
        ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
    ):
        points = mesh.vertices.copy()
        heights = surface.partition_heights(points[:, :2])
        if not np.isfinite(heights).all():
            return None
        points[:, 2] += heights
        products.append((material, points, mesh.triangles))
    return tuple(products)


def _fit_bore(section, grades, terrain, lattice, frozen, guides):
    clearance = (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M)
    limits = {"grade": MAXIMUM_RAIL_GRADE, "grade_change": MAXIMUM_GRADE_CHANGE}
    fit = fit_floor(section, grades, lattice, None, clearance, **limits)
    if fit is not None:
        return tunnel_surface(section, *fit[:2])
    system = floor_constraints(section, grades, clearance=clearance, **limits)
    vertices, faces = lattice
    shared = fit_shared_terrain(
        [section],
        [system],
        terrain,
        vertices,
        faces,
        frozen,
        guides,
        conform_portals=False,
    )
    if shared is None:
        return None
    (floor,), headroom, lift = shared
    displacement = np.zeros(len(vertices))
    displacement[lift.vertices] = lift.displacement
    return tunnel_surface(section, floor, headroom, displacement, lift)


def plan_rail_tunnels(
    graph,
    project,
    courses,
    formations,
    extent,
    protected,
    occupied,
    vertices,
    quads,
    height,
    *,
    features,
    frozen,
):
    if graph is None or not formations:
        return ()
    routes = tuple(tunnel_alignments(graph, project, courses))
    if not routes:
        return ()
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
    ground = GroundSections(vertices, quads, height, ())
    protected = shapely.union_all(protected)
    occupied = shapely.union_all(occupied)
    upper = [row for row in features if row[2].get("class") != "rail"]
    _, guides, _, _ = upper_routes(upper, extent, set())
    immutable = shapely.union_all([extent.boundary, *frozen])
    claimed, result = set(), []
    for axis, leads in routes:
        first, last = (_matching_formation(lead, formations) for lead in leads)
        if first is None or last is None or first.formation == last.formation:
            continue
        owners = frozenset((first.formation, last.formation))
        if owners & claimed:
            continue
        peers = [f.footprint for i, f in enumerate(formations) if i not in owners]
        covers = shapely.union_all([protected, *peers])
        ((line, stations),) = tunnel_routes(
            axis,
            [[first.approach.length], [last.approach.length]],
            first.approach,
            last.approach,
        )
        section = prepare_tunnel(
            line,
            RAIL_BORE_WIDTH_M,
            stations,
            extent,
            covers,
            occupied,
            terrain,
            ground,
            height,
            (vertices, faces),
            rail_floor=True,
        )
        if section is None:
            continue
        prior = section.pavement.prior.copy()
        prior[[0, -1]] = first.elevation, last.elevation
        section = replace(section, pavement=replace(section.pavement, prior=prior))
        bore = _fit_bore(
            section,
            (-first.grade, last.grade),
            terrain,
            (vertices, faces),
            shapely.union_all([immutable, occupied, *peers]),
            guides,
        )
        if bore is None or bore.openings.intersection(covers).area > AREA_TOLERANCE_M2:
            continue
        hardware = _track_hardware(bore)
        if hardware is None:
            continue
        result.append(RailTunnel(bore, hardware, owners))
        occupied = occupied.union(covered_ground(vertices, faces, bore))
        claimed.update(owners)
    return tuple(result)


def draw_rail_tunnel(meshes, tunnel, height):
    draw_terrain_tunnel(meshes, tunnel.bore, height, floor_material="rail ballast")
    for material, points, triangles in tunnel.hardware:
        meshes.add(material, points, triangles)
