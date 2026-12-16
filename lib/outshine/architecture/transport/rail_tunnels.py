"""Fit mapped rail bores together with their attached ballast formations."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import chain
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import FootprintIndex
from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.geometry.sampling import (
    SURFACE_FACE_LIMIT,
    SURFACE_QUERY_LIMIT,
    SurfaceSampler,
)
from outshine.terrain.ground_surface import clip_route_areas, terrain_triangles
from outshine.terrain.lattice import context_terrain

from .elevated_rail import BALLAST_DEPTH, BALLAST_WIDTH
from .passage_pavement import GroundSections
from .rail_approaches import (
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
)
from .rail_approaches import (
    RAIL_CONTACT_TOLERANCE_M as CONTACT_TOLERANCE_M,
)
from .rail_ballast import RailBoreConnection
from .rail_bore_junctions import RailJunctionBore, draw_rail_junction
from .rail_cut_crossings import CuttingCrossing, draw_cut_crossing
from .rail_cutting_sites import RailCuttingFloor
from .rail_design import DEFAULT_RAIL_DESIGN, RailDesign, default_rail_design
from .rail_hardware import RailRecipe, build_rail_hardware, rail_hardware_sections
from .rail_parameters import RAIL_BORE_CLEARANCE_M, RAIL_BORE_WIDTH_M
from .rail_routes import (
    ground_rail_extensions,
    surface_rail_courses,
    tunnel_rail_courses,
)
from .rail_tunnel_floor import fit_context_floor
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    MINIMUM_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
)
from .road_tunnels import (
    LINING_DEPTH,
    TerrainTunnel,
    covered_ground,
    draw_terrain_tunnel,
    fit_floor,
    floor_constraints,
    prepare_tunnel,
    tunnel_surface,
    wall_panels,
)
from .route_tiles import geography
from .shared_rail import refit_rail_bed
from .surface_rail import plan_surface_rail
from .tunnel_pair_height import fit_shared_terrain
from .tunnel_pair_layout import tunnel_routes, upper_routes

AREA_TOLERANCE_M2 = 1e-5
RAIL_APPROACH_REACH_M = (
    RAIL_BORE_CLEARANCE_M + LINING_DEPTH
) / MAXIMUM_RAIL_GRADE + 2 * MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE


@dataclass(frozen=True, slots=True)
class RailTunnel:
    bore: TerrainTunnel | RailJunctionBore
    hardware: tuple[tuple[str, np.ndarray, np.ndarray], ...]
    replaced_formations: frozenset[int]
    retained_ends: tuple[tuple[int, shapely.LineString], ...] = ()
    clip_bounds: tuple[float, float, float, float] | None = None
    covered_footprint: shapely.Geometry | None = None
    enclosures: tuple[shapely.Polygon, ...] = ()
    gallery_base_m: float | None = None
    gallery_portals: tuple[tuple[int, shapely.Polygon], ...] = ()
    road_crossing: CuttingCrossing | None = None
    closed_end: bool = False
    portal_enclosures: tuple[shapely.Polygon, ...] = ()
    cutting_floor: RailCuttingFloor | None = None
    gauge_m: float = DEFAULT_RAIL_DESIGN.track.gauge_m
    gallery_approaches: tuple[np.ndarray, ...] = ()


@dataclass(frozen=True, slots=True)
class RailTie:
    formation: int | None
    elevation: float
    grade: float
    approach: shapely.LineString
    section: shapely.LineString | None = None
    support: shapely.Geometry | None = None
    continuation: shapely.LineString | None = None
    requires_refit: bool = False


@dataclass(frozen=True, slots=True)
class RailAlignment:
    axis: shapely.LineString
    ties: tuple[RailTie, RailTie]
    design: RailDesign = DEFAULT_RAIL_DESIGN

    @property
    def replaced(self):
        return frozenset(
            tie.formation
            for tie in self.ties
            if tie.section is None and tie.formation is not None
        )

    @property
    def retained(self):
        return frozenset(
            tie.formation
            for tie in self.ties
            if tie.formation is not None and tie.section is not None
        )


def _replacement_tie(lead, index, formation, *, retained=None):
    start = np.asarray(
        lead.coords[0] if retained is None else retained.approach.coords[-1]
    )
    points = formation.centreline
    direct = np.linalg.norm(points[0] - start)
    reverse = np.linalg.norm(points[-1] - start)
    if reverse < direct:
        points = points[::-1]
    if min(direct, reverse) > CONTACT_TOLERANCE_M:
        return None
    if retained is None:
        end = shapely.Point(points[-1])
        if not lead.dwithin(end, CONTACT_TOLERANCE_M):
            return None
        approach = substring(lead, 0, lead.project(end))
        if (
            shapely.LineString(points).hausdorff_distance(approach)
            > CONTACT_TOLERANCE_M
        ):
            return None
    else:
        # Remove redundant samples left by cropping a straight switch exit.
        approach = shapely.LineString(
            [*list(retained.approach.coords)[:-1], *points]
        ).simplify(CONTACT_TOLERANCE_M)
        if not approach.is_simple:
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
    if not np.isfinite(z).all():
        return None
    requires_refit = np.ptp(z) > CONTACT_TOLERANCE_M
    if requires_refit and formation.layout is None:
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
        continuation=shapely.LineString(points),
        requires_refit=requires_refit,
    )


def _matching_formation(lead, formations, gauge_m=DEFAULT_RAIL_DESIGN.track.gauge_m):
    replacements = [
        tie
        for i, formation in enumerate(formations)
        if formation.gauge_m == gauge_m
        and not formation.running_axes
        and (tie := _replacement_tie(lead, i, formation)) is not None
    ]
    if replacements:
        return replacements[0] if len(replacements) == 1 else None
    choices = []
    for i, formation in enumerate(formations):
        if formation.gauge_m != gauge_m:
            continue
        axes = formation.running_axes or (shapely.LineString(formation.centreline),)
        contacts = {}
        for axis in axes:
            points = np.asarray(axis.coords)
            for oriented in (points, points[::-1]):
                tie = _retained_tie(lead, i, formation, oriented)
                if tie is not None:
                    contacts[tie.approach.coords[-1]] = tie
        choices.extend(contacts.values())
    if len(choices) > 1:
        # A tunnel cannot reach a later joint through an existing track bed.
        choices = [
            tie
            for tie in choices
            if not any(
                other.formation != tie.formation
                and tie.approach.intersection(
                    formations[other.formation].footprint
                ).length
                > CONTACT_TOLERANCE_M
                for other in choices
            )
        ]
    return choices[0] if len(choices) == 1 else None


def portal_curve(start, stop, incoming, outgoing, forward):
    leg = np.linalg.norm(stop - start) / 3
    control = np.array([start, start + leg * incoming, stop - leg * outgoing, stop])
    velocity = 3 * np.diff(control, axis=0)
    speed = np.min(velocity @ forward)
    acceleration = np.linalg.norm(2 * np.diff(velocity, axis=0), axis=1).max()
    if speed <= 0 or acceleration * MINIMUM_TURN_RADIUS_M > speed**2:
        return None
    count = max(1, int(np.ceil(np.sqrt(acceleration / (8 * TURN_CHORD_ERROR_M)))))
    t = np.linspace(0, 1, count + 1)[:, None]
    u = 1 - t
    return np.hstack((u**3, 3 * u**2 * t, 3 * u * t**2, t**3)) @ control


def _deck_aligned_approach(lead, outgoing):
    points = np.asarray(lead.coords)
    end = points[-1]
    span = end - points[-2]
    span_length = np.linalg.norm(span)
    if span_length <= CONTACT_TOLERANCE_M:
        return None
    incoming = span / span_length
    turn = np.linalg.norm(outgoing - incoming)
    if turn * BALLAST_WIDTH <= 2 * CONTACT_TOLERANCE_M:
        return lead
    if incoming @ outgoing < 0.97:
        return None

    straight = RailRecipe().sleeper_width_m
    stop = end - straight * outgoing
    reach = 4 * MINIMUM_TURN_RADIUS_M * turn + 2 * straight
    maximum_shift = (RAIL_BORE_WIDTH_M - BALLAST_WIDTH) / 2
    admissible = lead.buffer(maximum_shift)
    for run in reach * np.array([1.0, 1.125, 1.25]):
        if run >= span_length - CONTACT_TOLERANCE_M:
            return None
        start = end - run * incoming
        curve = portal_curve(start, stop, incoming, outgoing, incoming)
        if curve is None:
            continue
        line = shapely.LineString(np.vstack((points[:-1], curve, end)))
        if line.is_simple and admissible.covers(line):
            return line
    return None


def _deck_connections(graph, project):
    proven = defaultdict(list)
    for portal in graph.portals:
        mode, _, role, _, _ = portal.structure.domain
        if mode != "rail" or role != "bridge":
            continue
        points = np.asarray(
            [
                geography(p)
                for p in (
                    portal.ground.point,
                    portal.structure_next,
                    portal.ground_next,
                )
            ]
        )
        anchor, neighbour, ground_next = project(*points.T)
        along = neighbour - anchor
        proven[tuple(anchor)].append(
            (along / np.linalg.norm(along), shapely.Point(ground_next))
        )
    return {point: options[0] for point, options in proven.items() if len(options) == 1}


def _ballast_cap(point, tangent):
    normal = tangent[::-1] * [1, -1]
    return shapely.LineString(
        point + np.array([-1, 1])[:, None] * normal * BALLAST_WIDTH / 2
    )


def _deck_ports(graph, project, decks, approaches):
    proven = _deck_connections(graph, project)
    ports = defaultdict(list)
    if not proven:
        return ports
    for deck in decks:
        if deck.mode != "rail":
            continue
        for track in deck.tracks:
            xy = np.asarray(track.coords)
            if not any(tuple(point) in proven for point in xy[[0, -1]]):
                continue
            recipe = deck.track_recipe(track)
            hardware, _ = build_rail_hardware(xy, 0, recipe)
            if hardware is None:
                continue
            bed = track.buffer(BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre")
            bed = bed.intersection(deck.footprint)
            for end, neighbour in ((0, 1), (-1, -2)):
                point = xy[end]
                junction = proven.get(tuple(point))
                if junction is None:
                    continue
                expected, ground_next = junction
                tangent = xy[neighbour] - point
                tangent /= np.linalg.norm(tangent)
                if (
                    np.linalg.norm(tangent - expected) * BALLAST_WIDTH
                    > CONTACT_TOLERANCE_M
                ):
                    continue
                cap = _ballast_cap(point, tangent)
                if bed.boundary.buffer(CONTACT_TOLERANCE_M).covers(cap):
                    ports[tuple(point)].append(
                        (
                            float(deck.height(point)),
                            tangent,
                            cap,
                            ground_next,
                            bed,
                            approaches.get((track, end)),
                            recipe.gauge_m,
                        )
                    )
    return ports


def _matching_tie(lead, formations, deck_ports, design=DEFAULT_RAIL_DESIGN):
    choice = deck_ports.get(lead.coords[-1], ())
    if not choice:
        return _matching_formation(lead, formations, design.track.gauge_m)
    if len(choice) != 1:
        return None
    ((elevation, tangent, cap, ground_next, bed, formation, gauge),) = choice
    if gauge != design.track.gauge_m:
        return None
    if not lead.dwithin(ground_next, CONTACT_TOLERANCE_M):
        return None
    if formation is not None:
        if formation.gauge_m != gauge:
            return None
        tie = _retained_tie(lead, None, formation, formation.centreline[::-1])
        if tie is not None and not tie.requires_refit:
            return replace(tie, support=formation.footprint)
        return None
    approach = _deck_aligned_approach(lead, tangent)
    if approach is None:
        return None
    return RailTie(None, elevation + BALLAST_DEPTH, 0.0, approach, cap, bed)


def _track_hardware(bore, recipe=DEFAULT_RAIL_DESIGN.track):
    count, width = bore.points.shape[:2]
    centres = bore.points[:, [0, -1], :2].mean(axis=1)
    stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(centres, axis=0), axis=1))]
    reach = np.hypot(recipe.sleeper_length_m, recipe.sleeper_width_m) / 2
    section_ids = np.arange(count)
    start = np.maximum(0, np.searchsorted(stations, stations - reach) - 1)
    stop = np.minimum(count - 1, np.searchsorted(stations, stations + reach))
    face_panels = bore.faces.min(axis=1) // width
    faces = bore.faces
    if np.any(np.diff(face_panels.astype(np.int64)) < 0):
        order = np.argsort(face_panels, kind="stable")
        face_panels, faces = face_panels[order], faces[order]
    offsets = np.searchsorted(face_panels, section_ids)
    faces_per_panel = np.diff(offsets).max()
    halo = (section_ids - start).max() + (stop - section_ids).max()
    station_limit = SURFACE_FACE_LIMIT // faces_per_panel + 1 - halo
    if station_limit < 2:
        return None
    support = bore.footprint.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(support)
    products = []
    last = 0
    for first, last, rails, sleepers in rail_hardware_sections(
        centres,
        support,
        recipe=recipe,
        vertex_limit=SURFACE_QUERY_LIMIT,
        station_limit=station_limit,
    ):
        lo, hi = start[first], stop[last]
        local_faces = faces[offsets[lo] : offsets[hi], ::-1] - lo * width
        surface = SurfaceSampler(
            Mesh(bore.points[lo : hi + 1].reshape(-1, 3), local_faces),
            xy_tolerance_m=3e-6,
            height_tolerance_m=4e-6,
        )
        for material, mesh in (("rail head", rails), ("rail sleeper", sleepers)):
            if not len(mesh.triangles):
                continue
            points = mesh.vertices.copy()
            heights = surface.partition_heights(points[:, :2])
            if not np.isfinite(heights).all():
                return None
            points[:, 2] += heights
            products.append((material, points, mesh.triangles))
    return tuple(products) if last == count - 1 else None


def _matched_alignments(
    graph,
    project,
    courses,
    formations,
    *,
    deck_ports=None,
    design_for=default_rail_design,
):
    deck_ports = {} if deck_ports is None else deck_ports
    for axis, leads, ways in tunnel_rail_courses(graph, project, courses):
        design = design_for(axis, ways=ways)
        if design is None:
            continue
        first, last = (
            _matching_tie(lead, formations, deck_ports, design) for lead in leads
        )
        if (
            first is not None
            and last is not None
            and (first.formation is None or first.formation != last.formation)
        ):
            yield RailAlignment(axis, (first, last), design)


def _adjacent_bores(alignments):
    if len(alignments) < 2:
        return {}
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


def _bore_route(alignment):
    first, last = alignment.ties
    (route,) = tunnel_routes(
        alignment.axis,
        [[first.approach.length], [last.approach.length]],
        first.approach,
        last.approach,
    )
    return route


def _prepare_bore(
    alignment, extent, covers, occupied, terrain, ground, height, lattice, *, route=None
):
    first, last = alignment.ties
    line, stations = _bore_route(alignment) if route is None else route
    widths = (
        (BALLAST_WIDTH,)
        if any(tie.section is not None for tie in alignment.ties)
        else (BALLAST_WIDTH, None)
    )
    track = alignment.design.track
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
            approach_width_limits=(
                track.gauge_m,
                track.sleeper_length_m + 4 * CONTACT_TOLERANCE_M,
            ),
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
            if any(
                tie.support is not None
                and section.footprint.intersection(tie.support).area > AREA_TOLERANCE_M2
                for tie in alignment.ties
            ):
                continue
            prior = section.pavement.prior.copy()
            prior[[0, -1]] = first.elevation, last.elevation
            return replace(section, pavement=replace(section.pavement, prior=prior))
    return None


def _fixed_bores(sections, grades, lattice, designs):
    clearance = (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M)
    fits = [
        fit_floor(
            section,
            end,
            lattice,
            None,
            clearance,
            grade=design.maximum_bore_grade,
            grade_change=MAXIMUM_GRADE_CHANGE,
        )
        for section, end, design in zip(sections, grades, designs, strict=True)
    ]
    if all(fit is not None for fit in fits):
        return tuple(
            tunnel_surface(section, *fit[:2])
            for section, fit in zip(sections, fits, strict=True)
        )
    return ()


def _lift_bores(sections, grades, terrain, lattice, frozen, guides, designs):
    clearance = (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M)
    systems = [
        floor_constraints(
            section,
            end,
            clearance=clearance,
            grade=design.maximum_bore_grade,
            grade_change=MAXIMUM_GRADE_CHANGE,
        )
        for section, end, design in zip(sections, grades, designs, strict=True)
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


def _coupled_bores(
    alignments, sections, grades, formations, retained, height, tunnels, overpasses
):
    if any(alignment.design != DEFAULT_RAIL_DESIGN for alignment in alignments):
        return None
    shared = set.intersection(*(set(item.retained) for item in alignments)) - retained
    candidates = [i for i in sorted(shared) if formations[i].layout is not None]
    if len(candidates) != 1:
        return None
    [index] = candidates
    if any(
        tie.requires_refit and tie.formation != index
        for item in alignments
        for tie in item.ties
    ):
        return None
    connections = []
    for alignment, section, end_grades in zip(
        alignments, sections, grades, strict=True
    ):
        [end] = [i for i, tie in enumerate(alignment.ties) if tie.formation == index]
        continuation = alignment.ties[end].continuation
        if continuation is None:
            return None
        connections.append(
            RailBoreConnection(
                section, continuation, -end, end_grades[1 - end], RAIL_BORE_CLEARANCE_M
            )
        )
    revised = refit_rail_bed(
        formations[index], connections, height, tunnels, overpasses
    )
    if revised is None:
        return None
    bed, bores = revised
    return bores, index, bed


def _rail_tunnel_products(alignments, bores, covers):
    if not bores:
        return ()
    products = []
    for alignment, bore in zip(alignments, bores, strict=True):
        if bore is None or bore.openings.intersection(covers).area > AREA_TOLERANCE_M2:
            return ()
        hardware = _track_hardware(bore, alignment.design.track)
        if hardware is None:
            return ()
        retained_ends = tuple(
            (tie.formation, tie.section)
            for tie in alignment.ties
            if tie.formation is not None and tie.section is not None
        )
        products.append(
            RailTunnel(
                bore,
                hardware,
                alignment.replaced,
                retained_ends,
                gauge_m=alignment.design.track.gauge_m,
            )
        )
    return tuple(products)


def _context_terrain(corridor, vertices, outside_height):
    return context_terrain(corridor, vertices, outside_height, RAIL_BORE_WIDTH_M / 2)


def _context_tie(
    lead,
    extent,
    formations,
    ports,
    outside_height,
    design=DEFAULT_RAIL_DESIGN,
    *,
    outside_bridge=None,
):
    if extent.covers(shapely.Point(lead.coords[0])):
        tie = _matching_tie(lead, formations, ports, design)
        if tie is None or tie.formation is None or tie.section is None:
            return tie
        formation = formations[tie.formation]
        if (
            formation.layout is None
            and not formation.running_axes
            and not formation.deck_hardware
        ):
            extended = _replacement_tie(lead, tie.formation, formation, retained=tie)
            if extended is not None:
                return extended
        return tie if not tie.requires_refit else None

    approach = substring(lead, 0, min(lead.length, RAIL_APPROACH_REACH_M))
    if not extent.disjoint(approach.buffer(RAIL_BORE_WIDTH_M / 2)):
        return None
    if outside_bridge is not None and (tie := outside_bridge(lead, design)) is not None:
        return tie
    return _source_tunnel_tie(lead, approach, outside_height, design)


def _source_tunnel_tie(lead, approach, outside_height, design):
    if approach.length <= CONTACT_TOLERANCE_M:
        return None
    domain = approach.envelope.buffer(RAIL_BORE_WIDTH_M).envelope
    built = plan_surface_rail(
        (),
        domain,
        outside_height,
        blocked=(),
        routes=(approach,),
        design_for=lambda _: design,
    )
    tie = _matching_formation(
        lead, [formation for formation, _ in built], design.track.gauge_m
    )
    return replace(tie, formation=None) if tie is not None else None


def _portal_adjustments(layout, occupied):
    line, stations = layout
    reach = float(np.ceil(2 * RAIL_BORE_WIDTH_M))
    original = np.asarray(line.coords)
    knots = np.r_[0, np.cumsum(np.linalg.norm(np.diff(original, axis=0), axis=1))]
    for portal in stations:
        if not reach < portal < line.length - reach:
            continue
        section = substring(line, portal - reach, portal + reach)
        collision = section.buffer(
            RAIL_BORE_WIDTH_M / 2, cap_style="flat", join_style="mitre"
        ).intersection(occupied)
        if collision.is_empty:
            continue
        point = np.asarray(line.interpolate(portal).coords[0])
        direction = np.subtract(
            line.interpolate(portal + PROFILE_SPACING_M / 2).coords[0],
            line.interpolate(portal - PROFILE_SPACING_M / 2).coords[0],
        )
        length = np.linalg.norm(direction)
        if length <= CONTACT_TOLERANCE_M:
            continue
        normal = direction[::-1] * [1, -1] / length
        side = (np.asarray(collision.centroid.coords[0]) - point) @ normal
        if abs(side) <= CONTACT_TOLERANCE_M:
            continue
        normal *= -np.sign(side)
        count = 1 + 2 * int(np.ceil(reach / PROFILE_SPACING_M))
        extra = np.linspace(portal - reach, portal + reach, count)
        gaps = abs(extra[:, None] - knots)
        extra = extra[gaps.min(axis=1) > PROFILE_SPACING_M / 20]
        sampled = np.sort(np.r_[knots, extra])
        points = shapely.get_coordinates(shapely.line_interpolate_point(line, sampled))
        window = np.clip((sampled - portal) / reach, -1, 1)
        weight = (1 + np.cos(np.pi * window)) / 2
        for distance in ALIGNMENT_ALLOWANCE_M * np.arange(1, 9) / 8:
            moved = points + distance * weight[:, None] * normal
            revised = shapely.LineString(moved)
            if revised.is_simple and not revised.is_ring:
                along = np.r_[
                    0, np.cumsum(np.linalg.norm(np.diff(moved, axis=0), axis=1))
                ]
                yield revised, tuple(np.interp(stations, sampled, along))


def _portal_enclosures(layout, candidates):
    line, mouths = layout
    enclosures = {}
    for mouth, inward in zip(mouths, (1, -1), strict=True):
        entrance = line.interpolate(mouth)
        interior = line.interpolate(mouth + inward * RAIL_BORE_WIDTH_M)
        cross_section = interior.buffer(RAIL_BORE_WIDTH_M / 2)
        matches = {}
        for footprint, top in candidates.items():
            if footprint.boundary.distance(
                entrance
            ) > RAIL_BORE_WIDTH_M / 2 or not footprint.covers(cross_section):
                continue
            crossing = footprint.intersection(line)
            if not isinstance(crossing, shapely.LineString):
                continue
            ends = sorted(
                line.project(shapely.Point(p)) for p in crossing.boundary.geoms
            )
            if len(ends) != 2 or ends[0] <= 0 or ends[1] >= line.length:
                continue
            opening = ends[0] if inward > 0 else ends[1]
            if abs(opening - mouth) <= RAIL_BORE_WIDTH_M / 2:
                matches[footprint] = top
        if len(matches) == 1:
            enclosures.update(matches)
    return enclosures


def _enclosed_openings(bore, enclosures):
    accepted = []
    if not enclosures:
        return ()
    first, last = bore.covered
    width = bore.points.shape[1]
    panels = bore.faces.min(axis=1) // width
    floor = bore.points.reshape(-1, 3)[bore.faces[(panels < first) | (panels >= last)]]
    shapes = shapely.polygons(floor[:, :, :2])
    for footprint, top in enclosures.items():
        cut = shapely.area(shapely.intersection(footprint, shapes)) > AREA_TOLERANCE_M2
        if not cut.any():
            continue
        if floor[cut, :, 2].max() + bore.clearance + LINING_DEPTH > top:
            return None
        accepted.append(footprint)
    return tuple(accepted)


def _lining_at_portals(cells, covered, enclosures):
    first, last = covered
    limits = [first, last]
    for footprint in enclosures:
        for end, exterior in enumerate((cells[:first][::-1], cells[last:])):
            if (
                len(exterior) == 0
                or footprint.intersection(exterior[0]).area <= AREA_TOLERANCE_M2
            ):
                continue
            contained = shapely.covers(footprint, exterior)
            stop = np.flatnonzero(~contained[1:])
            reach = (int(stop[0]) + 1) if len(stop) else len(exterior)
            if reach >= 2:
                step = -1 if end == 0 else 1
                limits[end] = covered[end] + step * reach
    return tuple(limits)


def _fit_context_layout(
    route,
    layout,
    corridor,
    extent,
    contacts,
    covers,
    occupied,
    vertices,
    outside_height,
    enclosures,
):
    design_cover, protected_cover = covers
    ground, quads, height = _context_terrain(corridor, vertices, outside_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    lattice = ground, faces
    terrain = shapely.STRtree(shapely.polygons(ground[faces, :2]))
    section = _prepare_bore(
        route,
        corridor.envelope,
        design_cover,
        occupied,
        terrain,
        GroundSections(ground, quads, height, ()),
        height,
        lattice,
        route=layout,
    )
    if section is None or any(
        section.footprint.intersection(contact).area > AREA_TOLERANCE_M2
        for contact in contacts
    ):
        return None
    first_tie, last_tie = route.ties
    grades = (-first_tie.grade, last_tie.grade)
    stable = fit_context_floor(
        section,
        grades,
        grade=route.design.maximum_bore_grade,
        grade_change=MAXIMUM_GRADE_CHANGE,
    )
    products = ()
    if stable is not None:
        bore = tunnel_surface(section, stable, RAIL_BORE_CLEARANCE_M)
        products = _rail_tunnel_products((route,), (bore,), protected_cover)
    if not products:
        bores = _fixed_bores((section,), (grades,), lattice, (route.design,))
        products = _rail_tunnel_products((route,), bores, protected_cover)
    if not products:
        return None
    [product] = products
    hosts = _enclosed_openings(product.bore, enclosures)
    if hosts is None:
        return None
    local_bore = replace(
        product.bore,
        openings=clip_route_areas((product.bore.openings,), extent),
        footprint=clip_route_areas((product.bore.footprint,), extent),
        lining=_lining_at_portals(section.cells, product.bore.covered, hosts)
        if hosts
        else None,
    )
    first, last = product.bore.covered
    covered = shapely.union_all(section.cells[first:last], grid_size=1e-6)
    return replace(
        product,
        bore=local_bore,
        clip_bounds=extent.bounds,
        covered_footprint=covered,
        enclosures=hosts,
        portal_enclosures=hosts,
    )


def _fit_context_bore(
    route,
    extent,
    formations,
    protected,
    formation_index,
    occupied,
    vertices,
    outside_height,
    portal_enclosures,
    station_walks,
):
    contacts = tuple(formations[j].footprint for j in sorted(route.retained))
    layout = _bore_route(route)
    for trial in chain((layout,), _portal_adjustments(layout, occupied)):
        corridor = trial[0].buffer(
            RAIL_BORE_WIDTH_M + CONTACT_TOLERANCE_M,
            cap_style="square",
            join_style="mitre",
        )
        scope = corridor.envelope
        enclosures = _portal_enclosures(trial, portal_enclosures)
        pieces, owners = protected.clipped(scope)
        obstacles = [
            shape
            for shape, owner in zip(pieces, owners, strict=True)
            if protected.sources[owner] not in enclosures
        ]
        if station_walks is not None:
            # Interior walkways belong to the hall. Outdoor crossings still need cover.
            walks = station_walks.occupied(scope)
            for hall in enclosures:
                walks = walks.difference(hall)
            obstacles.append(walks)
        solid = shapely.union_all(obstacles)
        pieces, owners = formation_index.clipped(scope)
        peers = [
            (j, shape)
            for j, shape in zip(owners, pieces, strict=True)
            if j not in route.replaced
        ]
        design_cover = shapely.union_all(
            [solid, *(shape for j, shape in peers if j not in route.retained)]
        )
        covers = (
            design_cover,
            shapely.union_all([solid, *(shape for _, shape in peers)]),
        )
        product = _fit_context_layout(
            route,
            trial,
            corridor,
            extent,
            contacts,
            covers,
            occupied,
            vertices,
            outside_height,
            enclosures,
        )
        if product is not None:
            return product
    return None


def _context_lead_trials(leads, extent, extend):
    yield leads
    extensions, next_ends = [], []
    for lead in leads:
        extended = (
            lead
            if extent.covers(shapely.Point(lead.coords[0]))
            else extend(lead, RAIL_APPROACH_REACH_M)
        )
        extensions.append(extended)
        if len(extended.coords) == len(lead.coords):
            next_ends.append(lead)
            continue
        first_new = extended.coords[len(lead.coords)]
        distance = shapely.Point(lead.coords[-1]).distance(shapely.Point(first_new))
        station = (
            np.ceil((lead.length + distance) / PROFILE_SPACING_M) * PROFILE_SPACING_M
        )
        end = min(
            extended.length,
            RAIL_APPROACH_REACH_M,
            station,
        )
        next_ends.append(substring(extended, 0, end))
    previous = leads
    for trial in (tuple(next_ends), tuple(extensions)):
        if trial != previous:
            yield trial
            previous = trial


def _context_bores(
    graph,
    project,
    formations,
    ports,
    extent,
    protected,
    occupied,
    vertices,
    outside_height,
    claimed,
    retained,
    design_for,
    portal_enclosures,
    outside_deck,
    station_walks,
):
    courses = tuple(surface_rail_courses(graph, project))
    extend = ground_rail_extensions(graph, project)
    connections = _deck_connections(graph, project) if outside_deck is not None else {}
    protected = FootprintIndex(protected)
    if station_walks is not None:
        station_walks = FootprintIndex((station_walks,))
    formation_index = FootprintIndex(f.footprint for f in formations)

    def bridge_tie(lead, design):
        point = lead.coords[-1]
        connection = connections.get(point)
        if connection is None:
            return None
        tangent, ground_next = connection
        if not lead.dwithin(ground_next, CONTACT_TOLERANCE_M):
            return None
        approach = _deck_aligned_approach(lead, tangent)
        if approach is None:
            return None
        height = outside_deck(point, design.track.gauge_m, RAIL_APPROACH_REACH_M)
        if height is None:
            return None
        return RailTie(
            None, height + BALLAST_DEPTH, 0.0, approach, _ballast_cap(point, tangent)
        )

    for axis, leads, ways in tunnel_rail_courses(graph, project, courses):
        if extent.covers(axis) or not axis.intersects(extent):
            continue
        design = design_for(axis, ways=ways)
        if design is None:
            continue
        if not extent.covers(shapely.Point(leads[0].coords[0])) and extent.covers(
            shapely.Point(leads[1].coords[0])
        ):
            axis, leads = shapely.reverse(axis), leads[::-1]
        for trial in _context_lead_trials(leads, extent, extend):
            if any(
                not (lead_design := design_for(lead))
                or lead_design.track != design.track
                for lead in trial
            ):
                continue
            ties = tuple(
                _context_tie(
                    lead,
                    extent,
                    formations,
                    ports,
                    outside_height,
                    design,
                    outside_bridge=bridge_tie,
                )
                for lead in trial
            )
            if any(tie is None for tie in ties):
                continue
            route = RailAlignment(axis, ties, design)
            owners, contacts = route.replaced, route.retained
            if owners & (claimed | retained | contacts) or contacts & claimed:
                break
            product = _fit_context_bore(
                route,
                extent,
                formations,
                protected,
                formation_index,
                occupied,
                vertices,
                outside_height,
                portal_enclosures,
                station_walks,
            )
            if product is None:
                continue
            occupied = shapely.union_all(
                [occupied, product.bore.footprint, product.covered_footprint]
            )
            claimed.update(owners)
            retained.update(contacts)
            yield product
            break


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
    decks=(),
    deck_approaches=(),
    tunnels=(),
    overpasses=(),
    context_graph=None,
    outside_height=None,
    outside_deck=None,
    design_for=default_rail_design,
    portal_enclosures=None,
    station_walks=None,
):
    if graph is None:
        return (), {}
    ports = _deck_ports(graph, project, decks, deck_approaches) if decks else {}
    routes = tuple(
        _matched_alignments(
            graph, project, courses, formations, deck_ports=ports, design_for=design_for
        )
    )
    if not routes and context_graph is None:
        return (), {}
    adjacent = _adjacent_bores(routes)
    faces = terrain_triangles(quads)
    lattice = vertices, faces
    terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
    ground = GroundSections(vertices, quads, height, ())
    protected_surfaces = tuple(protected)
    protected = shapely.union_all((*protected_surfaces, station_walks))
    occupied = shapely.union_all(occupied)
    upper = [row for row in features if row[2].get("class") != "rail"]
    _, guides, _, _ = upper_routes(upper, extent, set())
    immutable = shapely.union_all([extent.boundary, *frozen])
    claimed, retained, result = set(), set(), []
    refitted = {}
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
            if any(section is None for section in sections) or (
                len(sections) == 2
                and sections[0].footprint.intersects(sections[1].footprint)
            ):
                continue
            if any(
                section.footprint.intersection(peers[j]).area > AREA_TOLERANCE_M2
                for item, section in zip(group, sections, strict=True)
                for j in item.retained
            ):
                continue
            grades = [(-item.ties[0].grade, item.ties[1].grade) for item in group]
            designs = tuple(item.design for item in group)
            requires_refit = any(
                tie.requires_refit for item in group for tie in item.ties
            )
            bores = (
                ()
                if requires_refit
                else _fixed_bores(sections, grades, lattice, designs)
            )
            products = _rail_tunnel_products(group, bores, covers)
            if not bores:
                coupled = _coupled_bores(
                    group,
                    sections,
                    grades,
                    formations,
                    retained,
                    height,
                    tunnels,
                    overpasses,
                )
                if coupled is not None:
                    bores, index, bed = coupled
                    products = _rail_tunnel_products(group, bores, covers)
                    if products:
                        refitted[index] = bed
                if not products and not requires_refit:
                    protected_ground = shapely.union_all(
                        [immutable, occupied, *peers.values()]
                    )
                    bores = _lift_bores(
                        sections,
                        grades,
                        terrain,
                        lattice,
                        protected_ground,
                        guides,
                        designs,
                    )
                    products = _rail_tunnel_products(group, bores, covers)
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
    if context_graph is not None:
        result.extend(
            _context_bores(
                context_graph,
                project,
                formations,
                ports,
                extent,
                protected_surfaces,
                occupied,
                vertices,
                outside_height,
                claimed,
                retained,
                design_for,
                portal_enclosures or {},
                outside_deck,
                station_walks,
            )
        )
    return tuple(result), refitted


def tunnel_meshes(meshes, tunnel):
    if tunnel.clip_bounds is None:
        return meshes

    def add(material, points, faces):
        crop, local_faces = crop_triangles(points, faces, tunnel.clip_bounds)
        if len(local_faces):
            meshes.add(material, crop, local_faces)

    return SimpleNamespace(add=add)


def draw_rail_tunnel(meshes, tunnel, height, crossing_openings=None):
    if isinstance(tunnel.bore, RailJunctionBore):
        draw_rail_junction(meshes, tunnel.bore, height)
        for material, points, triangles in tunnel.hardware:
            meshes.add(material, points, triangles)
        return
    draw = tunnel_meshes(meshes, tunnel)
    draw_terrain_tunnel(
        draw,
        tunnel.bore,
        height,
        floor_material="rail ballast",
        covered_meshes=meshes if tunnel.clip_bounds is not None else None,
    )
    if tunnel.closed_end:
        rim = tunnel.bore.points[-1]
        edges = np.stack((rim[:-1], rim[1:]), axis=1)
        wall_panels(meshes, edges, edges + [0, 0, tunnel.bore.clearance])
    if tunnel.road_crossing is not None:
        draw_cut_crossing(
            draw,
            tunnel.road_crossing,
            tunnel.bore.openings if crossing_openings is None else crossing_openings,
            height,
        )
    coverage = tunnel.covered_footprint
    if coverage is not None:
        coverage = coverage.buffer(CONTACT_TOLERANCE_M)
        shapely.prepare(coverage)
    for material, points, triangles in tunnel.hardware:
        if coverage is None:
            draw.add(material, points, triangles)
            continue
        enclosed = shapely.intersects_xy(coverage, *points[:, :2].T)[triangles].all(
            axis=1
        )
        draw.add(material, points, triangles[~enclosed])
        used, faces = np.unique(triangles[enclosed], return_inverse=True)
        if len(faces):
            meshes.add(material, points[used], faces.reshape(-1, 3))


def rail_tunnel_clearance(tunnels):
    floor = np.concatenate(
        [
            faces
            for t in tunnels
            for faces in (
                t.bore.points.reshape(-1, 3)[t.bore.faces],
                *t.gallery_approaches,
            )
        ]
    )
    return ClearanceCut(floor, RAIL_BORE_CLEARANCE_M)
