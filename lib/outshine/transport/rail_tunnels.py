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

from .elevated_rail import BALLAST_WIDTH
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


@dataclass(frozen=True, slots=True)
class RailAlignment:
    axis: shapely.LineString
    ties: tuple[RailTie, RailTie]

    @property
    def formations(self):
        return frozenset(tie.formation for tie in self.ties)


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


def _matched_alignments(graph, project, courses, formations):
    for axis, leads in tunnel_alignments(graph, project, courses):
        first, last = (_matching_formation(lead, formations) for lead in leads)
        if first is not None and last is not None and first.formation != last.formation:
            yield RailAlignment(axis, (first, last))


def _adjacent_bores(alignments):
    axes = [alignment.axis for alignment in alignments]
    index = shapely.STRtree(axes)
    reach = 3 * RAIL_BORE_WIDTH_M
    neighbours = defaultdict(list)
    for i, j in zip(*index.query(axes, "dwithin", reach), strict=True):
        if j <= i or alignments[i].formations & alignments[j].formations:
            continue
        if axes[i].hausdorff_distance(axes[j]) <= reach:
            neighbours[i].append(j)
            neighbours[j].append(i)
    return {
        i: adjacent[0]
        for i, adjacent in neighbours.items()
        if len(adjacent) == 1 and neighbours[adjacent[0]] == [i]
    }


def _prepare_bore(
    alignment, extent, covers, occupied, terrain, ground, height, lattice
):
    first, last = alignment.ties
    ((line, stations),) = tunnel_routes(
        alignment.axis,
        [[first.approach.length], [last.approach.length]],
        first.approach,
        last.approach,
    )
    for approach_width in (None, BALLAST_WIDTH):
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
            lattice,
            rail_floor=True,
            approach_width=approach_width,
        )
        if section is not None:
            prior = section.pavement.prior.copy()
            prior[[0, -1]] = first.elevation, last.elevation
            return replace(section, pavement=replace(section.pavement, prior=prior))
    return None


def _fit_bores(sections, grades, terrain, lattice, frozen, guides):
    clearance = (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M)
    limits = {"grade": MAXIMUM_RAIL_GRADE, "grade_change": MAXIMUM_GRADE_CHANGE}
    fits = [
        fit_floor(section, end, lattice, None, clearance, **limits)
        for section, end in zip(sections, grades, strict=True)
    ]
    if all(fit is not None for fit in fits):
        return tuple(
            tunnel_surface(section, *fit[:2])
            for section, fit in zip(sections, fits, strict=True)
        )
    systems = [
        floor_constraints(section, end, clearance=clearance, **limits)
        for section, end in zip(sections, grades, strict=True)
    ]
    vertices, faces = lattice
    shared = fit_shared_terrain(
        sections,
        systems,
        terrain,
        vertices,
        faces,
        frozen,
        guides,
        allow_minimum=False,
        conform_portals=False,
    )
    if shared is None:
        return ()
    floors, headroom, lift = shared
    displacement = np.zeros(len(vertices))
    displacement[lift.vertices] = lift.displacement
    return tuple(
        tunnel_surface(section, floor, headroom, displacement, lift if i == 0 else None)
        for i, (section, floor) in enumerate(zip(sections, floors, strict=True))
    )


def _rail_tunnel_products(
    alignments, sections, covers, terrain, lattice, frozen, guides
):
    if any(section is None for section in sections):
        return ()
    if len(sections) == 2 and sections[0].footprint.intersects(sections[1].footprint):
        return ()
    grades = [
        (-first.grade, last.grade) for first, last in (a.ties for a in alignments)
    ]
    bores = _fit_bores(sections, grades, terrain, lattice, frozen, guides)
    if not bores:
        return ()
    products = []
    for alignment, bore in zip(alignments, bores, strict=True):
        if bore is None or bore.openings.intersection(covers).area > AREA_TOLERANCE_M2:
            return ()
        hardware = _track_hardware(bore)
        if hardware is None:
            return ()
        products.append(RailTunnel(bore, hardware, alignment.formations))
    return tuple(products)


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
    routes = tuple(_matched_alignments(graph, project, courses, formations))
    if not routes:
        return ()
    adjacent = _adjacent_bores(routes)
    faces = terrain_triangles(quads)
    lattice = vertices, faces
    terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
    ground = GroundSections(vertices, quads, height, ())
    protected = shapely.union_all(protected)
    occupied = shapely.union_all(occupied)
    upper = [row for row in features if row[2].get("class") != "rail"]
    _, guides, _, _ = upper_routes(upper, extent, set())
    immutable = shapely.union_all([extent.boundary, *frozen])
    claimed, result = set(), []
    for i, route in enumerate(routes):
        mate = adjacent.get(i)
        groups = (
            ((route, routes[mate]), (route,))
            if mate is not None and mate > i
            else ((route,),)
        )
        for group in groups:
            owners = frozenset().union(*(item.formations for item in group))
            if owners & claimed:
                continue
            peers = [f.footprint for j, f in enumerate(formations) if j not in owners]
            covers = shapely.union_all([protected, *peers])
            sections = [
                _prepare_bore(
                    item, extent, covers, occupied, terrain, ground, height, lattice
                )
                for item in group
            ]
            frozen = shapely.union_all([immutable, occupied, *peers])
            products = _rail_tunnel_products(
                group, sections, covers, terrain, lattice, frozen, guides
            )
            if products:
                result.extend(products)
                occupied = shapely.union_all(
                    [
                        occupied,
                        *(covered_ground(vertices, faces, p.bore) for p in products),
                    ]
                )
                claimed.update(owners)
                break
    return tuple(result)


def draw_rail_tunnel(meshes, tunnel, height):
    draw_terrain_tunnel(meshes, tunnel.bore, height, floor_material="rail ballast")
    for material, points, triangles in tunnel.hardware:
        meshes.add(material, points, triangles)
