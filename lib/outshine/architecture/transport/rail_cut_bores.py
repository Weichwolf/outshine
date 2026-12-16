"""Fit exposed rail cuttings from a surface formation into a mapped bore."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import chain, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M, route_sections
from outshine.terrain.ground_surface import clip_route_areas, terrain_triangles

from .passage_pavement import GroundSections, triangle_weights
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_bore_junctions import (
    PORT_TOLERANCE_M,
    build_rail_junction,
    plan_rail_junction,
    plan_rail_portal_junction,
)
from .rail_buffer_stops import buffer_stop
from .rail_cut_crossings import fit_cut_crossing, fit_under_cut_crossings, service_spurs
from .rail_cutting_sites import RailCuttingFloor, RailCuttingSite, rail_cutting_sites
from .rail_design import RailDesign
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from .rail_portal_approaches import fit_rail_portal_approach
from .rail_routes import (
    ground_rail_extensions,
    project_rail_courses,
    rail_portal_leads,
    rail_tunnel_parts,
    surface_rail_courses,
    trace_rail_chains,
)
from .rail_through_cut import RailBoreTie, fit_through_rail_cut, rail_profile_terrain
from .rail_tunnel_floor import (
    fit_bore_floor,
    fit_covered_suffix,
    overhead_floor_limits,
)
from .rail_tunnels import (
    AREA_TOLERANCE_M2,
    RAIL_APPROACH_REACH_M,
    RailTie,
    RailTunnel,
    _context_terrain,
    _context_tie,
    _deck_ports,
    _enclosed_openings,
    _source_tunnel_tie,
    _track_hardware,
)
from .road_tunnels import LINING_DEPTH, prepare_tunnel
from .route_portals import is_rail_cut


@dataclass(frozen=True, slots=True)
class BuriedContact:
    elevation: float
    grade: float = 0.0


@dataclass(frozen=True, slots=True)
class CuttingReach:
    axis: shapely.LineString
    lead: shapely.LineString | None
    cutting_length: float
    end: BuriedContact | None
    start: BuriedContact | None = None
    closed_end: bool = False
    underpass: bool = False


@dataclass(frozen=True, slots=True)
class TunnelCourse:
    nodes: tuple
    axis: shapely.LineString
    ways: frozenset
    lead: shapely.LineString | None


@dataclass(frozen=True, slots=True)
class ThroughCutting:
    site: RailCuttingSite
    bores: tuple[TunnelCourse, TunnelCourse]
    junctions: tuple[tuple[TunnelCourse, ...], tuple[TunnelCourse, ...]]


@dataclass(frozen=True, slots=True)
class ThroughCutContext:
    extent: shapely.Polygon
    formations: Sequence
    ports: dict
    protected: tuple
    occupied: shapely.Geometry
    rail: tuple[RailTunnel, ...]
    vertices: np.ndarray
    height: Callable[[np.ndarray], np.ndarray]
    design_for: Callable[..., RailDesign | None]
    extend: Callable[[shapely.LineString, float], shapely.LineString]


def _reverse_course(course):
    return replace(
        course, nodes=course.nodes[::-1], axis=shapely.reverse(course.axis), lead=None
    )


def _outlet_junction(course, heads):
    if course.lead is not None:
        return ()
    branches = tuple(
        branch
        for branch in heads[course.nodes[-1]]
        if branch.nodes[1] != course.nodes[-2]
    )
    return (_reverse_course(course), *branches) if len(branches) == 2 else ()


def _terminal_turnouts(junction, heads, through_nodes):
    for i, arm in enumerate(junction[1:], start=1):
        branches = tuple(
            course
            for course in heads[arm.nodes[-1]]
            if course.nodes[1] != arm.nodes[-2]
        )
        if (
            arm.lead is None
            and len(branches) == 2
            and all(
                course.nodes[-1] not in through_nodes
                and len(heads[course.nodes[-1]]) == 1
                for course in branches
            )
        ):
            yield i, (_reverse_course(arm), *branches)


def _cut_routes(graph, project):
    surface = {
        link for link in graph.rail_cut_links if is_rail_cut(link.structure.domain)
    }
    underground = {
        link for link in graph.rail_cut_links if link.structure.domain[2] == "tunnel"
    }
    if not underground:
        return
    portals = {
        port.structure: (port.ground, port.ground_next)
        for port in graph.portals
        if port.structure.domain[0] == "rail"
        and port.structure.domain[2] == "tunnel"
        and (port.enter_modes or port.exit_modes)
    }
    keys = {(link.ground, link.ground_next) for link in surface}
    ground = rail_portal_leads(
        keys | set(portals.values()), surface_rail_courses(graph, project), project
    )
    heads = defaultdict(list)
    parts, ways = [], defaultdict(set)
    for nodes, way in rail_tunnel_parts(graph):
        parts.append(nodes)
        for a, b in pairwise(nodes):
            ways[frozenset((a, b))].add(way)
    for nodes, axis in project_rail_courses(
        trace_rail_chains(parts, split_at_turns=False), project
    ):
        membership = frozenset(
            way for edge in pairwise(nodes) for way in ways[frozenset(edge)]
        )
        for course, line in ((nodes, axis), (nodes[::-1], shapely.reverse(axis))):
            far = ground.get(portals.get(course[-1]), ())
            heads[course[0]].append(
                TunnelCourse(
                    axis=line,
                    nodes=tuple(course),
                    ways=membership,
                    lead=next(iter(far)) if len(far) == 1 else None,
                )
            )
    through_nodes = (
        portals.keys()
        | {link.structure for link in underground}
        | {frontier.node for frontier in graph.frontiers}
        | {joint.tunnel for joint in graph.rail_tunnel_joints}
        | {node for join in graph.rail_layer_joins for node in (join.lower, join.upper)}
    )
    for site in rail_cutting_sites(graph, project):
        axis = site.axis
        entry, exit_ = site.ports
        if entry in underground and exit_ in underground:
            ends = [
                tuple(
                    course
                    for course in heads[port.structure]
                    if course.nodes[1].point == port.structure_next
                )
                for port in (entry, exit_)
            ]
            if all(len(end) == 1 for end in ends):
                first, last = ends[0][0], ends[1][0]
                yield ThroughCutting(
                    site,
                    (first, last),
                    (_outlet_junction(first, heads), _outlet_junction(last, heads)),
                )
            continue
        if exit_ in surface:
            axis = shapely.reverse(axis)
            entry, exit_ = exit_, entry
        if entry not in surface or exit_ not in underground:
            continue
        leads = ground[(entry.ground, entry.ground_next)]
        tunnels = [
            course
            for course in heads[exit_.structure]
            if course.nodes[1].point == exit_.structure_next
        ]
        if len(leads) == len(tunnels) == 1:
            [tunnel] = tunnels
            junction = _outlet_junction(tunnel, heads)
            yield (
                next(iter(leads)),
                axis,
                site,
                tunnel.axis,
                tunnel.ways,
                tunnel.lead,
                junction,
                tuple(_terminal_turnouts(junction, heads, through_nodes)),
            )


def _buried_handoff(
    tunnel, station, outside_height, *, margin=RAIL_CONTACT_TOLERANCE_M
):
    reach = 2 * RAIL_BORE_WIDTH_M
    spacing = min(PROFILE_SPACING_M, RAIL_BORE_WIDTH_M / 4)
    along = station + np.linspace(-reach, reach, 1 + int(np.ceil(2 * reach / spacing)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(tunnel, along))
    tangents = np.gradient(xy, axis=0)
    lengths = np.linalg.norm(tangents, axis=1)
    if (lengths <= RAIL_CONTACT_TOLERANCE_M).any():
        return None
    normal = tangents[:, [1, 0]] * [-1, 1] / lengths[:, None]
    cross = np.linspace(-RAIL_BORE_WIDTH_M / 2, RAIL_BORE_WIDTH_M / 2, 7)
    samples = (xy[:, None, :] + normal[:, None, :] * cross[None, :, None]).reshape(
        -1, 2
    )
    ground = outside_height(samples)
    if not np.isfinite(ground).all():
        return None
    return BuriedContact(
        float(ground.min()) - RAIL_BORE_CLEARANCE_M - LINING_DEPTH - margin
    )


def _far_handoff(tunnel, station, lead, outside_height):
    handoff = _buried_handoff(tunnel, station, outside_height, margin=LINING_DEPTH)
    if handoff is None:
        return None
    along = np.linspace(
        0, lead.length, 1 + int(np.ceil(lead.length / PROFILE_SPACING_M))
    )
    ground = outside_height(
        shapely.get_coordinates(shapely.line_interpolate_point(lead, along))
    )
    if not np.isfinite(ground).all():
        return None
    return BuriedContact(min(handoff.elevation, float(ground.min())))


def _covered_route_seat(axis, seat, overhead, grade):
    transition_grade = grade / 2
    corridor = axis.buffer(RAIL_BORE_WIDTH_M / 2, cap_style="flat", join_style="mitre")
    elevation = None
    for product in overhead:
        overlap = corridor.intersection(product.covered_footprint)
        if overlap.area <= AREA_TOLERANCE_M2:
            continue
        bore = product.bore
        triangles = bore.points.reshape(-1, 3)[bore.faces]
        polygons = shapely.polygons(triangles[:, :, :2])
        xy, owner = shapely.get_coordinates(
            shapely.intersection(polygons, overlap), return_index=True
        )
        weights = triangle_weights(triangles[owner, :, :2], xy)
        ceiling = np.sum(weights * triangles[owner, :, 2], axis=1)
        ceiling -= RAIL_BORE_CLEARANCE_M + LINING_DEPTH
        stations = shapely.line_locate_point(axis, shapely.points(xy))
        distance = np.maximum(0, axis.length - stations - RAIL_BORE_WIDTH_M)
        ramp = np.minimum(distance, transition_grade / MAXIMUM_GRADE_CHANGE)
        rise = MAXIMUM_GRADE_CHANGE * ramp * (distance - ramp / 2)
        ceiling_at_seat = float(np.min(ceiling + rise))
        elevation = min(
            seat.elevation if elevation is None else elevation, ceiling_at_seat
        )
    return None if elevation is None else BuriedContact(elevation)


def _cut_reaches(
    lead,
    cut,
    tunnel,
    far,
    extent,
    outside_height,
    *,
    grade,
    terminal_contact=None,
    overhead=(),
):
    reach = min(tunnel.length, RAIL_APPROACH_REACH_M)
    if terminal_contact is not None and tunnel.length <= 2 * reach:
        approach = shapely.LineString([*cut.coords, *tunnel.coords[1:]])
        if extent.intersects(approach) or extent.intersects(lead):
            yield CuttingReach(approach, lead, cut.length, terminal_contact)
        return
    margin = 2 * RAIL_BORE_WIDTH_M
    station = (
        reach
        if tunnel.length > 2 * margin and tunnel.length - reach > margin
        else tunnel.length / 2
    )
    handoff = (
        _buried_handoff(tunnel, station, outside_height)
        if (far is not None or terminal_contact is not None)
        and tunnel.length > 2 * margin
        else None
    )
    prefix = substring(tunnel, 0, station if handoff is not None else reach)
    near = shapely.LineString([*cut.coords, *prefix.coords[1:]])
    if extent.intersects(near) or extent.intersects(lead):
        yield CuttingReach(near, lead, cut.length, handoff)
    if handoff is None:
        return
    if terminal_contact is not None:
        interior = substring(tunnel, station, tunnel.length)
        if extent.intersects(interior):
            yield CuttingReach(interior, None, 0.0, terminal_contact, handoff)
        return
    terminal = tunnel.length - RAIL_APPROACH_REACH_M
    second = (
        _far_handoff(tunnel, terminal, far, outside_height)
        if terminal > station + 2 * margin
        else None
    )
    underpass = False
    if second is not None:
        interior = substring(tunnel, station, terminal)
        if overhead:
            adjusted = _covered_route_seat(interior, second, overhead, grade)
            if adjusted is not None:
                underpass = True
                second = adjusted
        if extent.intersects(interior):
            yield CuttingReach(
                interior, None, 0.0, second, handoff, underpass=underpass
            )
    continuation = shapely.reverse(
        substring(tunnel, terminal if second is not None else station, tunnel.length)
    )
    if extent.intersects(continuation) or extent.intersects(far):
        yield CuttingReach(
            continuation, far, 0.0, second or handoff, underpass=underpass
        )


def _junction_for(
    courses,
    design,
    design_for,
    blocked,
    vertices,
    outside_height,
    *,
    anchor=None,
    extend=None,
):
    if len(courses) != 3 or (
        anchor is None and not any(course.lead is not None for course in courses)
    ):
        return None
    grade = design.maximum_bore_grade
    for course in courses:
        other = design_for(course.axis, ways=course.ways)
        if other is None or other.track != design.track:
            return None
        grade = min(grade, other.maximum_bore_grade)
        if course.lead is not None:
            surface = design_for(course.lead)
            if surface is None or surface.track != design.track:
                return None
    arms = tuple((course.nodes, course.axis) for course in courses)
    junction = plan_rail_junction(arms)
    if (
        junction is None
        and extend is not None
        and all(course.lead is not None for course in courses[1:])
    ):
        arms = (
            arms[0],
            *(
                (
                    course.nodes,
                    shapely.LineString(
                        [
                            *course.axis.coords,
                            *extend(course.lead, RAIL_APPROACH_REACH_M).coords[1:],
                        ]
                    ),
                )
                for course in courses[1:]
            ),
        )
        junction = plan_rail_portal_junction(
            arms, [course.axis.coords[-1] for course in courses[1:]]
        )
    if (
        junction is None
        or junction.footprint.intersection(blocked).area > AREA_TOLERANCE_M2
    ):
        return None
    envelope = junction.footprint.buffer(RAIL_BORE_WIDTH_M)
    if junction.roof is None:
        ground, faces, height = _context_terrain(envelope, vertices, outside_height)
        under_roof = junction.footprint
    else:
        ground, faces, height = rail_profile_terrain(
            envelope, junction.reaches[0].coords[0], outside_height
        )
        under_roof = junction.roof
    polygons = shapely.polygons(ground[terrain_triangles(faces), :2])
    index = shapely.STRtree(polygons)
    points = shapely.get_coordinates(
        shapely.intersection(under_roof, polygons[index.query(under_roof)])
    )
    cover = outside_height(points)
    if not len(cover) or not np.isfinite(cover).all():
        return None
    outlet = min(
        (
            float(outside_height(np.asarray(course.lead.coords)).min())
            for course in courses
            if course.lead is not None
        ),
        default=np.inf if anchor is None else anchor.elevation,
    )
    if not np.isfinite(outlet):
        return None
    elevation = min(
        outlet, float(cover.min()) - RAIL_BORE_CLEARANCE_M - 2 * LINING_DEPTH
    )
    terrain = height(points)
    if not np.isfinite(terrain).all():
        return None
    if junction.roof is None:
        if np.any(terrain < elevation + RAIL_BORE_CLEARANCE_M + LINING_DEPTH):
            return None
    else:
        cover_floor = min(float(terrain.min()), float(cover.min()))
        elevation = min(outlet, cover_floor - RAIL_BORE_CLEARANCE_M - LINING_DEPTH)
        outside = junction.footprint.difference(under_roof)
        xy = shapely.get_coordinates(
            shapely.intersection(outside, polygons[index.query(outside)])
        )
        grade_height = height(xy)
        if not len(grade_height) or not np.isfinite(grade_height).all():
            return None
        elevation = min(elevation, float(grade_height.min()))
    built = build_rail_junction(junction, elevation, design.track)
    if built is None:
        return None
    bore, hardware = built
    return (
        junction,
        BuriedContact(elevation),
        RailTunnel(
            bore,
            hardware,
            frozenset(),
            covered_footprint=under_roof,
            gauge_m=design.track.gauge_m,
        ),
        replace(design, maximum_bore_grade=grade),
    )


def _junction_reaches(junction, courses, seat, extent, outside_height, connected=None):
    for i, (arm, course) in enumerate(
        zip(junction.reaches[1:], courses[1:], strict=True), start=1
    ):
        if i == connected:
            continue
        if course.lead is not None:
            if extent.intersects(arm) or extent.intersects(course.lead):
                yield CuttingReach(shapely.reverse(arm), course.lead, 0.0, seat)
            continue
        end = arm.length - 2 * RAIL_BORE_WIDTH_M
        if end <= 2 * RAIL_BORE_WIDTH_M or not extent.intersects(arm):
            continue
        collar = _buried_handoff(arm, end, outside_height, margin=LINING_DEPTH)
        if collar is not None:
            yield CuttingReach(
                substring(arm, 0, end),
                None,
                0.0,
                BuriedContact(min(seat.elevation, collar.elevation)),
                seat,
            )


def _terminal_turnout_plan(
    turnouts, room, courses, design_for, blocked, vertices, outside_height
):
    if len(turnouts) != 1:
        return None
    [(i, ends)] = turnouts
    junction, seat, _, design = room
    extra = _junction_for(
        ends,
        design,
        design_for,
        blocked.union(junction.footprint),
        vertices,
        outside_height,
        anchor=seat,
    )
    if extra is None:
        return None
    far, far_seat, _, _ = extra
    axis = courses[i].axis
    first = axis.project(shapely.Point(junction.reaches[i].coords[0]))
    last = axis.project(shapely.Point(far.reaches[0].coords[0]))
    if last - first <= RAIL_BORE_WIDTH_M:
        return None
    link = CuttingReach(substring(axis, first, last), None, 0.0, far_seat, seat)
    ends = []
    for arm in far.reaches[1:]:
        collar = _buried_handoff(
            arm, arm.length - 2 * RAIL_BORE_WIDTH_M, outside_height, margin=LINING_DEPTH
        )
        if collar is None:
            return None
        contact = BuriedContact(min(far_seat.elevation, collar.elevation))
        ends.append(CuttingReach(arm, None, 0.0, contact, far_seat, closed_end=True))
    return i, extra, (link, *ends)


def _cover_start(line, mouth, protected):
    width = RAIL_BORE_WIDTH_M
    layout = route_sections(
        line,
        width,
        spread_miters=True,
        width_profile=(
            [0, max(0, mouth - width / 2), mouth, line.length],
            [BALLAST_WIDTH, BALLAST_WIDTH, width, width],
        ),
    )
    if layout is None:
        return None
    stations, _, cells, _ = layout
    contact = np.flatnonzero(shapely.intersects(cells, protected))
    if len(contact) and stations[contact[0]] < mouth:
        return max(0.0, stations[contact[0]] - PROFILE_SPACING_M)
    return mouth


def _crossing_enclosures(line, candidates):
    hosts = {}
    for footprint, roof in candidates.items():
        crossing = footprint.intersection(line)
        if crossing.geom_type != "LineString" or crossing.is_empty:
            continue
        if any(
            footprint.covers(shapely.Point(end))
            for end in (line.coords[0], line.coords[-1])
        ):
            continue
        middle = crossing.interpolate(0.5, normalized=True)
        if footprint.covers(middle.buffer(RAIL_BORE_WIDTH_M / 2)):
            hosts[footprint] = roof
    return hosts


def _host_floor_limits(section, hosts):
    limits = np.full(len(section.station), np.inf)
    for footprint, roof in hosts.items():
        overlap = shapely.area(shapely.intersection(section.cells, footprint))
        panels = np.flatnonzero(overlap > AREA_TOLERANCE_M2)
        limit = roof - RAIL_BORE_CLEARANCE_M - LINING_DEPTH - RAIL_CONTACT_TOLERANCE_M
        np.minimum.at(limits, panels, limit)
        np.minimum.at(limits, panels + 1, limit)
    return tuple(((i,), (1.0,), limits[i]) for i in np.flatnonzero(np.isfinite(limits)))


def _interior_floor(section, first, last, grade, outside_height):
    ground = outside_height(section.sections.mean(axis=1))
    if not np.isfinite(ground).all():
        return None
    depth = RAIL_BORE_CLEARANCE_M + 2 * LINING_DEPTH
    bottom = float(ground.min()) - depth
    station = section.station
    slope = grade / 2
    return np.maximum(
        bottom,
        np.maximum(
            first.elevation - slope * station,
            last.elevation - slope * (station[-1] - station),
        ),
    )


def _fit_cut_bore(
    line,
    mouth,
    tie,
    design,
    protected,
    occupied,
    vertices,
    outside_height,
    hosts,
    handoff=None,
    spurs=(),
    crossing_obstacles=None,
    crossings=(),
    overhead=(),
):
    width = RAIL_BORE_WIDTH_M
    buried = isinstance(tie, BuriedContact)
    corridor = line.buffer(width, cap_style="square", join_style="mitre")
    ground, quads, height = _context_terrain(corridor, vertices, outside_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(ground[faces, :2]))
    start = 0.0 if buried else _cover_start(line, mouth, protected)
    if start is None or (not buried and start <= RAIL_CONTACT_TOLERANCE_M):
        return None
    lattice = ground, faces
    section = prepare_tunnel(
        line,
        width,
        (start, line.length),
        corridor.envelope,
        protected,
        occupied,
        terrain,
        GroundSections(ground, quads, height, ()),
        height,
        lattice,
        rail_floor=True,
        approach_width=None if buried else BALLAST_WIDTH,
        approach_width_limits=(
            design.track.gauge_m,
            design.track.sleeper_length_m + 4 * RAIL_CONTACT_TOLERANCE_M,
        ),
        buried_start=buried,
        buried_end=True,
        require_midpoint_cover=False,
    )
    if section is None:
        return None
    if not buried and (
        tie.section is not None
        and tie.section.hausdorff_distance(shapely.LineString(section.sections[0]))
        > 1e-6
    ):
        return None
    if not buried and (
        tie.support is not None
        and section.footprint.intersection(tie.support).area > AREA_TOLERANCE_M2
    ):
        return None
    crossing, shared = None, ()
    if buried:
        floor_limits = tuple(
            row
            for product in overhead
            if section.footprint.intersection(product.covered_footprint).area
            > AREA_TOLERANCE_M2
            for row in overhead_floor_limits(
                section.pavement,
                product.bore.points.reshape(-1, 3),
                product.bore.faces,
                RAIL_BORE_CLEARANCE_M + LINING_DEPTH,
            )
        )
        bore = fit_bore_floor(
            section,
            lattice,
            tie,
            handoff,
            (None, None),
            grade=design.maximum_bore_grade,
            floor_maxima=floor_limits,
            preferred_floor=_interior_floor(
                section, tie, handoff, design.maximum_bore_grade, outside_height
            ),
        )
    else:
        cover = section.overlap
        panels = cover.sections.min(axis=1)
        in_cut = (section.station[panels] >= tie.approach.length) & (
            section.station[panels] < start
        )
        maxima = _host_floor_limits(section, hosts) + tuple(
            zip(
                cover.sections[in_cut],
                cover.road_weights[in_cut],
                cover.height[in_cut] + BALLAST_DEPTH,
                strict=True,
            )
        )
        first = replace(tie, grade=-tie.grade)
        grade = design.maximum_bore_grade
        shared = tuple(
            existing
            for existing in crossings
            if section.footprint.intersection(existing.footprint).area
            > AREA_TOLERANCE_M2
        )
        if shared:
            if handoff is None:
                return None
            bore = fit_under_cut_crossings(
                section, mouth, first, handoff, grade, maxima, protected, shared
            )
        else:
            bore = fit_covered_suffix(
                section,
                lattice,
                first,
                (None, None),
                last=handoff,
                grade=grade,
                floor_maxima=maxima,
            )
        if (
            bore is None
            and not shared
            and tie.section is not None
            and handoff is not None
            and spurs
        ):
            fit = fit_cut_crossing(
                section,
                line,
                mouth,
                first,
                handoff,
                grade,
                maxima,
                spurs,
                vertices,
                outside_height,
                protected,
                occupied.union(crossing_obstacles),
            )
            if fit is not None:
                bore, crossing = fit
    if bore is None or (
        crossing is None
        and not shared
        and bore.openings.intersection(protected).area > AREA_TOLERANCE_M2
    ):
        return None
    enclosures = _enclosed_openings(bore, hosts)
    if enclosures is None:
        return None
    hardware = _track_hardware(bore, design.track)
    if hardware is None:
        return None
    first, last = bore.covered
    cover = shapely.union_all(section.cells[first:last], grid_size=1e-6)
    return bore, hardware, cover, enclosures, crossing


def _cut_tie(lead, extent, formations, ports, outside_height, design):
    tie = _context_tie(lead, extent, formations, ports, outside_height, design)
    if tie is None or tie.requires_refit:
        return None
    if tie.formation is not None and tie.section is None:
        approach = substring(lead, 0, min(lead.length, RAIL_APPROACH_REACH_M))
        if not extent.covers(shapely.Point(approach.coords[-1])):
            canonical = _source_tunnel_tie(lead, approach, outside_height, design)
            if canonical is not None:
                return replace(canonical, formation=tie.formation)
    return tie


def _fit_reaches(
    reaches,
    design,
    formations,
    extent,
    protected,
    blocked,
    vertices,
    outside_height,
    portal_enclosures,
    ports,
    claimed,
    retained,
    spurs,
    obstacles,
    solved,
    crossings,
    overhead,
    cutting_site,
):
    products = []
    terminal_space = shapely.Polygon()
    underpasses = finished = 0
    for reach in reaches:
        below_yard = reach.start is not None and not reach.closed_end
        underpass = reach.underpass or (
            below_yard
            and any(
                reach.axis.dwithin(p.covered_footprint, RAIL_BORE_WIDTH_M / 2)
                for p in overhead
            )
        )
        underpasses += underpass
        tie, line, mouth, formation = reach.start, reach.axis, 0.0, None
        if reach.lead is not None:
            tie = _cut_tie(
                reach.lead, extent, formations, ports, outside_height, design
            )
            if tie is None or tie.formation in claimed | retained:
                continue
            formation = tie.formation
            mouth = tie.approach.length + reach.cutting_length
            line = shapely.LineString(
                [*shapely.reverse(tie.approach).coords, *line.coords[1:]]
            )
        if not line.is_simple:
            continue
        hosts = (
            {}
            if reach.start is not None
            else _crossing_enclosures(line, portal_enclosures)
        )
        support = tie.support if reach.lead is not None else None
        fixed = shapely.union_all(
            [
                *(
                    shape
                    for shape in protected
                    if shape not in hosts and shape is not support
                ),
                *(
                    entry.footprint
                    for i, entry in enumerate(formations)
                    if i != formation and i not in claimed
                ),
            ]
        )
        occupied = (
            blocked
            if below_yard
            else blocked.union(
                shapely.union_all([product.covered_footprint for product in overhead])
            )
        )
        fit = _fit_cut_bore(
            line,
            mouth,
            tie,
            design,
            fixed,
            occupied,
            vertices,
            outside_height,
            hosts,
            handoff=reach.end,
            spurs=spurs,
            crossing_obstacles=obstacles,
            crossings=(
                *crossings,
                *(p.road_crossing for p in products if p.road_crossing is not None),
            ),
            overhead=overhead if below_yard else (),
        )
        if fit is None:
            continue
        bore, hardware, cover, enclosures, crossing = fit
        occupied_local = solved.union(terminal_space)
        if occupied_local.intersection(bore.footprint).area > AREA_TOLERANCE_M2:
            continue
        if reach.closed_end:
            terminal_space = terminal_space.union(bore.footprint)
        else:
            solved = solved.union(bore.footprint)
        if crossing is not None:
            obstacles = obstacles.union(crossing.footprint)
        if reach.closed_end:
            hardware = (*hardware, *buffer_stop(bore, design.track.gauge_m))
        owners, contacts = frozenset(), ()
        if formation is not None:
            if tie.section is None:
                claimed.add(formation)
                owners = frozenset((formation,))
            else:
                retained.add(formation)
                contacts = ((formation, tie.section),)
        local = replace(
            bore,
            buried_start=reach.start is not None,
            buried_end=True,
            footprint=clip_route_areas((bore.footprint,), extent),
            openings=clip_route_areas((bore.openings,), extent),
        )
        cutting_floor = None
        if reach.cutting_length > 0:
            edges = bore.points[:, [0, -1], :2]
            stations = shapely.line_locate_point(
                line, shapely.points(edges.mean(axis=1))
            )
            start = mouth - reach.cutting_length
            rows = (stations[:-1] >= start - RAIL_CONTACT_TOLERANCE_M) & (
                stations[1:] <= mouth + RAIL_CONTACT_TOLERANCE_M
            )
            panels = shapely.polygons(
                np.concatenate((edges[:-1][rows], edges[1:, ::-1][rows]), axis=1)
            )
            clear = shapely.union_all(panels, grid_size=1e-6).intersection(
                bore.openings
            )
            if not clear.is_empty:
                cutting_floor = RailCuttingFloor(cutting_site, clear)
        products.append(
            RailTunnel(
                local,
                hardware,
                owners,
                contacts,
                extent.bounds,
                cover,
                enclosures=enclosures,
                road_crossing=crossing,
                closed_end=reach.closed_end,
                cutting_floor=cutting_floor,
                gauge_m=design.track.gauge_m,
            )
        )
        finished += underpass
    return (products, solved, obstacles) if underpasses == finished else None


def _joined_room(junction, products, extent, elevation):
    ends = [
        shapely.LineString(section[[0, -1], :2])
        for product in products
        for section in product.bore.points[[0, -1]]
        if np.all(abs(section[:, 2] - elevation) <= PORT_TOLERANCE_M)
    ]
    return all(
        any(port.hausdorff_distance(end) <= PORT_TOLERANCE_M for end in ends)
        for port in junction.ports
        if extent.intersects(port)
    )


def _portal_tie_trials(arm, lead, extent, formations, ports, outside_height, design):
    mouth = shapely.Point(arm.coords[0])
    if extent.covers(mouth):
        tie = _cut_tie(lead, extent, formations, ports, outside_height, design)
        if tie is not None:
            toe = shapely.Point(tie.approach.coords[-1])
            if not arm.dwithin(toe, RAIL_CONTACT_TOLERANCE_M):
                return
            tail = substring(arm, 0, arm.project(toe))
            if tail.geom_type == "LineString":
                yield replace(tie, approach=tail)
        return
    reach = min(arm.length, RAIL_APPROACH_REACH_M)
    for share in np.linspace(1.0, 0.75, 6):
        yield _source_tunnel_tie(
            arm, substring(arm, 0, share * reach), outside_height, design
        )


def _portal_departures(
    junction,
    seat,
    leads,
    design,
    extent,
    formations,
    ports,
    protected,
    blocked,
    outside_height,
    claimed,
    retained,
):
    products = []
    space = junction.footprint
    for port, arm, lead in zip(
        junction.ports[1:], junction.reaches[1:], leads, strict=True
    ):
        for tie in _portal_tie_trials(
            arm, lead, extent, formations, ports, outside_height, design
        ):
            if tie is None or tie.formation in claimed | retained:
                continue
            occupied = shapely.union_all(
                [
                    blocked,
                    *(area for area in protected if area is not tie.support),
                    *(
                        formation.footprint
                        for i, formation in enumerate(formations)
                        if i != tie.formation and i not in claimed
                    ),
                ]
            )
            fit = fit_rail_portal_approach(
                port, seat.elevation, tie, extent, occupied, outside_height, design
            )
            if fit is None:
                continue
            product, footprint = fit
            if footprint.intersection(space).area > AREA_TOLERANCE_M2:
                continue
            space = space.union(footprint)
            products.append(product)
            claimed.update(product.replaced_formations)
            retained.update(index for index, _ in product.retained_ends)
            break
        else:
            return None
    return products, space


def _through_rail_occupancy(context, higher=()):
    authorized = {id(product) for product in higher}
    footprints = [context.occupied]
    for product in context.rail:
        area = product.bore.footprint
        if id(product) in authorized:
            area = area.difference(product.cutting_floor.footprint)
        footprints.append(area)
        if product.covered_footprint is not None:
            footprints.append(product.covered_footprint)
    return shapely.union_all(footprints)


def _through_rail_junction(arms, context, design, blocked, claimed, retained):
    room = _junction_for(
        arms,
        design,
        context.design_for,
        blocked,
        context.vertices,
        context.height,
        extend=context.extend,
    )
    if room is None or room[0].roof is None:
        return None
    junction, seat, room_product, recipe = room
    fitted = _portal_departures(
        junction,
        seat,
        tuple(
            context.extend(course.lead, RAIL_APPROACH_REACH_M) for course in arms[1:]
        ),
        recipe,
        context.extent,
        context.formations,
        context.ports,
        context.protected,
        blocked,
        context.height,
        claimed,
        retained,
    )
    if fitted is None:
        return None
    products, space = fitted
    tie = RailBoreTie(seat.elevation, junction.ports[0])
    return (
        shapely.reverse(junction.reaches[0]),
        tie,
        room_product,
        products,
        space,
        recipe,
    )


def _fit_through_cutting(cutting, context, claimed, retained):
    site = cutting.site
    if not any(
        context.extent.intersects(axis)
        for axis in (site.axis, *(course.axis for course in cutting.bores))
    ):
        return None
    ways = frozenset(way for edge in site.sources for _, way in edge)
    design = context.design_for(site.axis, ways=ways)
    if design is None:
        return None
    blocked = _through_rail_occupancy(context)
    ties, bores, footprints, products = [], [], [], []
    for course, arms in zip(cutting.bores, cutting.junctions, strict=True):
        bore_design = context.design_for(course.axis, ways=course.ways)
        if bore_design is None or bore_design.track != design.track:
            return None
        grade = min(design.maximum_bore_grade, bore_design.maximum_bore_grade)
        axis = course.axis
        if course.lead is None:
            fitted = _through_rail_junction(
                arms, context, design, blocked, claimed, retained
            )
            if fitted is None:
                return None
            axis, tie, room, exits, space, recipe = fitted
            grade = min(grade, recipe.maximum_bore_grade)
            if any(
                space.intersection(area).area > AREA_TOLERANCE_M2 for area in footprints
            ):
                return None
            footprints.append(space)
            if context.extent.intersects(room.bore.footprint):
                products.append(room)
            products.extend(tail for tail in exits if not tail.bore.footprint.is_empty)
        else:
            surface = context.design_for(course.lead)
            if surface is None or surface.track != design.track:
                return None
            grade = min(grade, surface.maximum_bore_grade)
            tie = _cut_tie(
                course.lead,
                context.extent,
                context.formations,
                context.ports,
                context.height,
                design,
            )
            if tie is None or tie.formation in claimed | retained:
                return None
        design = replace(design, maximum_bore_grade=grade)
        ties.append(tie)
        bores.append(axis)

    direct = [tie for tie in ties if isinstance(tie, RailTie)]
    formation_ids = [tie.formation for tie in direct if tie.formation is not None]
    owners = set(formation_ids)
    if len(owners) != len(formation_ids) or owners & (claimed | retained):
        return None
    replaced = owners | claimed
    protected = shapely.union_all(
        [
            *(
                area
                for area in context.protected
                if all(area is not tie.support for tie in direct)
            ),
            *(
                item.footprint
                for i, item in enumerate(context.formations)
                if i not in replaced
            ),
        ]
    )
    junction_space = shapely.union_all(footprints)
    nodes = {node.point for node in site.nodes}
    higher = tuple(
        product
        for product in context.rail
        if product.cutting_floor is not None
        and product.cutting_floor.site.layer > site.layer
        and nodes.isdisjoint(node.point for node in product.cutting_floor.site.nodes)
        and site.axis.dwithin(
            product.cutting_floor.footprint,
            RAIL_BORE_WIDTH_M / 2 + RAIL_CONTACT_TOLERANCE_M,
        )
    )
    blocked = _through_rail_occupancy(context, higher).union(
        junction_space.buffer(-PORT_TOLERANCE_M)
    )
    product = fit_through_rail_cut(
        site,
        bores,
        ties,
        context.extent,
        protected,
        blocked,
        context.height,
        design,
        overhead=higher,
    )
    if product is None:
        return None
    products.append(product)
    return products, junction_space


def plan_rail_cut_bores(
    graph,
    project,
    formations,
    extent,
    protected,
    occupied,
    vertices,
    outside_height,
    design_for,
    existing,
    portal_enclosures,
    *,
    decks=(),
    deck_approaches=(),
    road_graph=None,
    crossing_obstacles=(),
    _include_terminal_turnouts=True,
):
    if graph is None or not graph.rail_cut_links:
        return ()
    ports = _deck_ports(graph, project, decks, deck_approaches) if decks else {}
    obstacles = (
        shapely.union_all(crossing_obstacles)
        if road_graph is not None
        else shapely.Polygon()
    )
    spurs = service_spurs(road_graph, project, extent)
    claimed = set().union(*(product.replaced_formations for product in existing))
    retained = {index for product in existing for index, _ in product.retained_ends}
    blocked = shapely.union_all(
        [
            *occupied,
            *(product.bore.footprint for product in existing),
            *(
                product.covered_footprint
                for product in existing
                if product.covered_footprint is not None
            ),
        ]
    )
    results = []
    through = []
    extend = None
    for route in _cut_routes(graph, project):
        if isinstance(route, ThroughCutting):
            through.append(route)
            continue
        lead, cut, cutting_site, tunnel, ways, far, courses, turnouts = route
        design = design_for(tunnel, ways=ways)
        if (
            design is None
            or not (surface_design := design_for(lead))
            or surface_design.track != design.track
        ):
            continue
        if far is not None and (
            (far_design := design_for(far)) is None or far_design.track != design.track
        ):
            far = None
        if courses and extend is None:
            extend = ground_rail_extensions(graph, project)
        room = _junction_for(
            courses,
            design,
            design_for,
            blocked,
            vertices,
            outside_height,
            extend=extend,
        )
        extension = (
            _terminal_turnout_plan(
                turnouts, room, courses, design_for, blocked, vertices, outside_height
            )
            if room is not None and room[0].roof is None and _include_terminal_turnouts
            else None
        )
        candidates = [(None, None)]
        if room is not None:
            candidates.insert(0, (room, None))
        if extension is not None:
            candidates.insert(0, (room, extension))
        for candidate, extension in candidates:
            solved = shapely.Polygon()
            terminal, exits, axis, recipe = None, (), tunnel, design
            extra_reaches, rooms, connected = (), [], None
            portal_products = ()
            next_claimed, next_retained = claimed.copy(), retained.copy()
            if extension is not None:
                connected, secondary, extra_reaches = extension
                extra_reaches = tuple(
                    reach for reach in extra_reaches if extent.intersects(reach.axis)
                )
            if candidate is not None:
                junction, terminal, _, recipe = candidate
                rooms.append(candidate)
                solved = junction.footprint
                axis = shapely.reverse(junction.reaches[0])
                if junction.roof is None:
                    exits = _junction_reaches(
                        junction, courses, terminal, extent, outside_height, connected
                    )
                else:
                    fitted = _portal_departures(
                        junction,
                        terminal,
                        tuple(
                            extend(course.lead, RAIL_APPROACH_REACH_M)
                            for course in courses[1:]
                        ),
                        recipe,
                        extent,
                        formations,
                        ports,
                        protected,
                        blocked,
                        outside_height,
                        next_claimed,
                        next_retained,
                    )
                    if fitted is None:
                        continue
                    portal_products, solved = fitted
            if extension is not None:
                rooms.append(secondary)
                solved = solved.union(secondary[0].footprint)
                recipe = secondary[3]
            overhead = tuple(product for product in results if product.closed_end)
            entrance = _cut_reaches(
                lead,
                cut,
                axis,
                far,
                extent,
                outside_height,
                grade=recipe.maximum_bore_grade,
                terminal_contact=terminal,
                overhead=overhead,
            )
            fit = _fit_reaches(
                chain(entrance, exits, extra_reaches),
                recipe,
                formations,
                extent,
                protected,
                blocked,
                vertices,
                outside_height,
                portal_enclosures,
                ports,
                next_claimed,
                next_retained,
                spurs,
                obstacles,
                solved,
                tuple(
                    p.road_crossing
                    for p in (*existing, *results)
                    if p.road_crossing is not None
                ),
                overhead,
                cutting_site,
            )
            if fit is None:
                return plan_rail_cut_bores(
                    graph,
                    project,
                    formations,
                    extent,
                    protected,
                    occupied,
                    vertices,
                    outside_height,
                    design_for,
                    existing,
                    portal_enclosures,
                    decks=decks,
                    deck_approaches=deck_approaches,
                    road_graph=road_graph,
                    crossing_obstacles=crossing_obstacles,
                    _include_terminal_turnouts=False,
                )
            products, solved, next_obstacles = fit
            local = [entry for entry in rooms if extent.intersects(entry[0].footprint)]
            if any(
                not _joined_room(
                    plan, (*products, *portal_products), extent, seat.elevation
                )
                for plan, seat, _, _ in local
            ):
                continue
            results.extend(product for _, _, product, _ in local)
            results.extend(products)
            results.extend(
                product
                for product in portal_products
                if not product.bore.footprint.is_empty
            )
            claimed, retained, obstacles = next_claimed, next_retained, next_obstacles
            blocked = blocked.union(solved)
            break
    if through:
        if extend is None:
            extend = ground_rail_extensions(graph, project)
        land = shapely.union_all(occupied)
        for cutting in sorted(through, key=lambda item: -item.site.layer):
            context = ThroughCutContext(
                extent,
                formations,
                ports,
                protected,
                land,
                (*existing, *results),
                vertices,
                outside_height,
                design_for,
                extend,
            )
            unmodelled = blocked.difference(_through_rail_occupancy(context))
            context = replace(context, occupied=land.union(unmodelled))
            next_claimed, next_retained = claimed.copy(), retained.copy()
            fitted = _fit_through_cutting(cutting, context, next_claimed, next_retained)
            if fitted is None:
                continue
            products, room_space = fitted
            results.extend(products)
            claimed, retained = next_claimed, next_retained
            for product in products:
                claimed.update(product.replaced_formations)
                retained.update(index for index, _ in product.retained_ends)
            blocked = shapely.union_all(
                [blocked, room_space, *(product.bore.footprint for product in products)]
            )
    return tuple(results)
