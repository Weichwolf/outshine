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
from .rail_approaches import (
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
)
from .rail_approaches import (
    RAIL_CONTACT_TOLERANCE_M as CONTACT_TOLERANCE_M,
)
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
AREA_TOLERANCE_M2 = 1e-5


@dataclass(frozen=True, slots=True)
class RailTunnel:
    bore: TerrainTunnel
    hardware: tuple[tuple[str, np.ndarray, np.ndarray], ...]
    replaced_formations: frozenset[int]
    retained_ends: tuple[tuple[int, shapely.LineString], ...] = ()


@dataclass(frozen=True, slots=True)
class RailTie:
    formation: int
    elevation: float
    grade: float
    approach: shapely.LineString
    section: shapely.LineString | None = None


@dataclass(frozen=True, slots=True)
class RailAlignment:
    axis: shapely.LineString
    ties: tuple[RailTie, RailTie]

    @property
    def replaced(self):
        return frozenset(tie.formation for tie in self.ties if tie.section is None)

    @property
    def retained(self):
        return frozenset(tie.formation for tie in self.ties if tie.section is not None)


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


def _replacement_tie(lead, index, formation):
    start = np.asarray(lead.coords[0])
    points = formation.centreline
    direct = np.linalg.norm(points[0] - start)
    reverse = np.linalg.norm(points[-1] - start)
    if reverse < direct:
        points = points[::-1]
    if min(direct, reverse) > CONTACT_TOLERANCE_M:
        return None
    end = shapely.Point(points[-1])
    if not lead.dwithin(end, CONTACT_TOLERANCE_M):
        return None
    approach = substring(lead, 0, lead.project(end))
    if shapely.LineString(points).hausdorff_distance(approach) > CONTACT_TOLERANCE_M:
        return None
    tip = points[-2:]
    z = formation.surface.partition_heights(tip)
    if not np.isfinite(z).all():
        return None
    grade = (z[1] - z[0]) / np.linalg.norm(tip[1] - tip[0])
    return RailTie(
        index,
        float(z[-1]),
        float(np.clip(grade, -MAXIMUM_RAIL_GRADE, MAXIMUM_RAIL_GRADE)),
        approach,
    )


def _retained_tie(lead, index, formation, points):
    anchor = shapely.Point(points[0])
    if not lead.dwithin(anchor, CONTACT_TOLERANCE_M):
        return None
    station = lead.project(anchor)
    if station <= CONTACT_TOLERANCE_M:
        return None
    approach = substring(lead, 0, station)
    before, end = np.asarray(approach.coords)[-2:]
    forward = end - before
    forward /= np.linalg.norm(forward)
    outgoing = points[1] - points[0]
    outgoing_length = float(np.linalg.norm(outgoing))
    if outgoing_length <= CONTACT_TOLERANCE_M:
        return None
    outgoing /= outgoing_length
    if np.linalg.norm(forward - outgoing) * BALLAST_WIDTH > 2 * CONTACT_TOLERANCE_M:
        return None
    normal = forward[::-1] * [1, -1]
    edge = shapely.LineString(
        end + np.array([-1, 1])[:, None] * normal * BALLAST_WIDTH / 2
    )
    if not formation.footprint.boundary.buffer(CONTACT_TOLERANCE_M).covers(edge):
        return None
    breaks = formation.breaks
    edge_knots = shapely.get_coordinates(shapely.intersection(breaks, edge))
    samples = np.vstack((end, np.asarray(edge.coords), edge_knots))
    z = formation.surface.partition_heights(samples)
    if not np.isfinite(z).all() or np.ptp(z) > CONTACT_TOLERANCE_M:
        return None
    reach = min(outgoing_length, 0.25)
    axis = shapely.LineString((points[0], points[0] + reach * outgoing))
    knots = shapely.get_coordinates(shapely.intersection(breaks, axis))
    distances = (knots - points[0]) @ outgoing
    ahead = distances[distances > CONTACT_TOLERANCE_M]
    first = min(reach, float(np.min(ahead, initial=reach)))
    probe = formation.surface.sample(np.asarray([points[0] + first * outgoing / 2]))
    direction = probe.normals_enu[0]
    if not np.isfinite(direction).all() or direction[2] <= 0:
        return None
    grade = -(direction[:2] @ outgoing) / direction[2]
    if abs(grade) > MAXIMUM_RAIL_GRADE + 1e-7:
        return None
    return RailTie(
        index,
        float(z[0]),
        float(np.clip(grade, -MAXIMUM_RAIL_GRADE, MAXIMUM_RAIL_GRADE)),
        approach,
        edge,
    )


def _matching_formation(lead, formations):
    replacements = [
        tie
        for i, formation in enumerate(formations)
        if not formation.running_axes
        and (tie := _replacement_tie(lead, i, formation)) is not None
    ]
    if replacements:
        return replacements[0] if len(replacements) == 1 else None
    choices = []
    for i, formation in enumerate(formations):
        axes = formation.running_axes or (shapely.LineString(formation.centreline),)
        contacts = {}
        for axis in axes:
            points = np.asarray(axis.coords)
            for oriented in (points, points[::-1]):
                tie = _retained_tie(lead, i, formation, oriented)
                if tie is not None:
                    contacts[tie.approach.coords[-1]] = tie
        choices.extend(contacts.values())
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
        if j <= i or alignments[i].replaced & alignments[j].replaced:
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
    widths = (BALLAST_WIDTH,) if alignment.retained else (None, BALLAST_WIDTH)
    for approach_width in widths:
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
            if any(
                tie.section is not None
                and tie.section.hausdorff_distance(
                    shapely.LineString(section.sections[i])
                )
                > CONTACT_TOLERANCE_M
                for i, tie in zip((0, -1), alignment.ties, strict=True)
            ):
                continue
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
        retained_ends = tuple(
            (tie.formation, tie.section)
            for tie in alignment.ties
            if tie.section is not None
        )
        products.append(RailTunnel(bore, hardware, alignment.replaced, retained_ends))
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
    claimed, retained, result = set(), set(), []
    for i, route in enumerate(routes):
        mate = adjacent.get(i)
        groups = (
            ((route, routes[mate]), (route,))
            if mate is not None and mate > i
            else ((route,),)
        )
        for group in groups:
            owners = frozenset().union(*(item.replaced for item in group))
            contacts = frozenset().union(*(item.retained for item in group))
            if owners & (claimed | retained | contacts) or contacts & claimed:
                continue
            peers = {
                j: f.footprint for j, f in enumerate(formations) if j not in owners
            }
            covers = shapely.union_all([protected, *peers.values()])
            sections = [
                _prepare_bore(
                    item,
                    extent,
                    shapely.union_all(
                        [
                            protected,
                            *(f for j, f in peers.items() if j not in item.retained),
                        ]
                    )
                    if item.retained
                    else covers,
                    occupied,
                    terrain,
                    ground,
                    height,
                    lattice,
                )
                for item in group
            ]
            if any(
                section is not None
                and section.footprint.intersection(peers[j]).area > AREA_TOLERANCE_M2
                for item, section in zip(group, sections, strict=True)
                for j in item.retained
            ):
                continue
            frozen = shapely.union_all([immutable, occupied, *peers.values()])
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
                retained.update(contacts)
                break
    return tuple(result)


def draw_rail_tunnel(meshes, tunnel, height):
    draw_terrain_tunnel(meshes, tunnel.bore, height, floor_material="rail ballast")
    for material, points, triangles in tunnel.hardware:
        meshes.add(material, points, triangles)
