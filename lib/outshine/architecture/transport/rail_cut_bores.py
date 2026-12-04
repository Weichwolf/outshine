"""Fit exposed rail cuttings from a surface formation into a mapped bore."""

from collections import defaultdict
from dataclasses import replace
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import clip_route_areas, terrain_triangles

from .bridge_passages import PROFILE_SPACING_M, route_sections
from .passage_pavement import GroundSections
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from .rail_routes import (
    project_rail_courses,
    rail_portal_leads,
    rail_tunnel_parts,
    surface_rail_courses,
    trace_rail_chains,
)
from .rail_tunnel_floor import fit_covered_suffix
from .rail_tunnels import (
    AREA_TOLERANCE_M2,
    RAIL_APPROACH_REACH_M,
    RailTunnel,
    _context_terrain,
    _context_tie,
    _enclosed_openings,
    _source_tunnel_tie,
    _track_hardware,
)
from .road_tunnels import LINING_DEPTH, prepare_tunnel
from .route_portals import is_rail_cut


def _cut_routes(graph, project):
    surface = {
        link.structure: link
        for link in graph.rail_cut_links
        if is_rail_cut(link.structure.domain)
    }
    underground = {
        link.ground: link
        for link in graph.rail_cut_links
        if link.structure.domain[2] == "tunnel"
    }
    if not surface or not underground:
        return
    keys = {(link.ground, link.ground_next) for link in surface.values()}
    ground = rail_portal_leads(keys, surface_rail_courses(graph, project), project)
    heads = defaultdict(list)
    parts, ways = [], defaultdict(set)
    for nodes, way in rail_tunnel_parts(graph):
        parts.append(nodes)
        for a, b in pairwise(nodes):
            ways[frozenset((a, b))].add(way)
    tunnel_ends = {link.structure for link in underground.values()}
    for nodes, axis in project_rail_courses(
        trace_rail_chains(parts, split_at_turns=False), project
    ):
        for course, line in ((nodes, axis), (nodes[::-1], shapely.reverse(axis))):
            if course[0] in tunnel_ends:
                membership = {
                    way for edge in pairwise(course) for way in ways[frozenset(edge)]
                }
                heads[course[0], course[1].point].append((line, membership))
    cuts = (path.nodes for path in graph.paths if is_rail_cut(path.attributes.domain))
    for nodes, axis in project_rail_courses(
        trace_rail_chains(cuts, split_at_turns=False), project
    ):
        if nodes[-1] in surface:
            nodes, axis = nodes[::-1], shapely.reverse(axis)
        entry, exit_ = surface.get(nodes[0]), underground.get(nodes[-1])
        if (
            entry is None
            or exit_ is None
            or nodes[1].point != entry.structure_next
            or nodes[-2].point != exit_.ground_next
        ):
            continue
        leads = ground[(entry.ground, entry.ground_next)]
        tunnels = heads[exit_.structure, exit_.structure_next]
        if len(leads) == len(tunnels) == 1:
            [(tunnel, membership)] = tunnels
            yield next(iter(leads)), axis, tunnel, membership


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


def _fit_cut_bore(
    line, mouth, tie, design, protected, occupied, vertices, outside_height, hosts
):
    width = RAIL_BORE_WIDTH_M
    corridor = line.buffer(width, cap_style="square", join_style="mitre")
    ground, quads, height = _context_terrain(corridor, vertices, outside_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(ground[faces, :2]))
    start = _cover_start(line, mouth, protected)
    if start is None or start <= tie.approach.length:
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
        approach_width=BALLAST_WIDTH,
        approach_width_limits=(
            design.track.gauge_m,
            design.track.sleeper_length_m + 4 * RAIL_CONTACT_TOLERANCE_M,
        ),
        buried_end=True,
        require_midpoint_cover=False,
    )
    if section is None:
        return None
    if (
        tie.section is not None
        and tie.section.hausdorff_distance(shapely.LineString(section.sections[0]))
        > 1e-6
    ):
        return None
    if (
        tie.support is not None
        and section.footprint.intersection(tie.support).area > AREA_TOLERANCE_M2
    ):
        return None
    cover = section.overlap
    panels = cover.sections.min(axis=1)
    in_cut = (section.station[panels] >= tie.approach.length) & (
        section.station[panels] < start
    )
    maxima = tuple(
        zip(
            cover.sections[in_cut],
            cover.road_weights[in_cut],
            cover.height[in_cut] + BALLAST_DEPTH,
            strict=True,
        )
    ) + _host_floor_limits(section, hosts)
    bore = fit_covered_suffix(
        section,
        lattice,
        replace(tie, grade=-tie.grade),
        (None, None),
        grade=design.maximum_bore_grade,
        floor_maxima=maxima,
    )
    if bore is None or bore.openings.intersection(protected).area > AREA_TOLERANCE_M2:
        return None
    enclosures = _enclosed_openings(bore, hosts)
    if enclosures is None:
        return None
    hardware = _track_hardware(bore, design.track)
    if hardware is None:
        return None
    first, last = bore.covered
    cover = shapely.union_all(section.cells[first:last], grid_size=1e-6)
    return bore, hardware, cover, enclosures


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
):
    if graph is None or not graph.rail_cut_links:
        return ()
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
    for lead, cut, tunnel, ways in _cut_routes(graph, project):
        suffix = substring(tunnel, 0, min(tunnel.length, RAIL_APPROACH_REACH_M))
        if not (extent.intersects(cut) or extent.intersects(suffix)):
            continue
        design = design_for(tunnel, ways=ways)
        if (
            design is None
            or not (surface_design := design_for(lead))
            or surface_design.track != design.track
        ):
            continue
        tie = _context_tie(lead, extent, formations, {}, outside_height, design)
        if tie is None or tie.requires_refit or tie.formation in claimed | retained:
            continue
        if tie.formation is not None and tie.section is None:
            approach = substring(lead, 0, min(lead.length, RAIL_APPROACH_REACH_M))
            if not extent.covers(shapely.Point(approach.coords[-1])):
                canonical = _source_tunnel_tie(lead, approach, outside_height, design)
                if canonical is not None:
                    tie = replace(canonical, formation=tie.formation)
        line = shapely.LineString(
            [*shapely.reverse(tie.approach).coords, *cut.coords[1:], *suffix.coords[1:]]
        )
        if not line.is_simple:
            continue
        hosts = _crossing_enclosures(line, portal_enclosures)
        fixed = shapely.union_all(
            [
                *(shape for shape in protected if shape not in hosts),
                *(
                    entry.footprint
                    for i, entry in enumerate(formations)
                    if i != tie.formation and i not in claimed
                ),
            ]
        )
        fit = _fit_cut_bore(
            line,
            tie.approach.length + cut.length,
            tie,
            design,
            fixed,
            blocked,
            vertices,
            outside_height,
            hosts,
        )
        if fit is None:
            continue
        bore, hardware, cover, enclosures = fit
        blocked = blocked.union(bore.footprint)
        owners, contacts = frozenset(), ()
        if tie.formation is not None:
            if tie.section is None:
                claimed.add(tie.formation)
                owners = frozenset((tie.formation,))
            else:
                retained.add(tie.formation)
                contacts = ((tie.formation, tie.section),)
        local = replace(
            bore,
            buried_end=True,
            footprint=clip_route_areas((bore.footprint,), extent),
            openings=clip_route_areas((bore.openings,), extent),
        )
        results.append(
            RailTunnel(
                local,
                hardware,
                owners,
                contacts,
                extent.bounds,
                cover,
                enclosures=enclosures,
            )
        )
    return tuple(results)
