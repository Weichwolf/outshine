"""Fit covered tram routes and their street contacts on one terrain lattice."""

from dataclasses import dataclass, replace
from itertools import product

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import terrain_triangles

from .heights import _face_gradients
from .passage_pavement import GroundSections
from .rail_parameters import (
    TRAM_BED_WIDTH_M,
    TRAM_GRADE_LIMIT,
)
from .rail_routes import surface_rail_courses, tunnel_rail_courses
from .road_tunnels import (
    LINING_DEPTH,
    TerrainTunnel,
    draw_terrain_tunnel,
    floor_constraints,
    prepare_tunnel,
    tunnel_surface,
)
from .tram_grades import GRADE_TOLERANCE
from .tram_overhead import draw_tram_overhead, permits_overhead
from .tram_rails import (
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
    draw_embedded_tram_surface,
    tram_rail_regions,
)
from .tram_routes import TRACK_ENVELOPE_M, TRAM_BODY_WIDTH_M
from .tram_wire import draw_tram_ramp_wires
from .tunnel_guards import draw_tunnel_approach_guards
from .tunnel_lighting import TunnelLuminaire, draw_tunnel_luminaires, tram_luminaires
from .tunnel_pair_height import fit_shared_terrain
from .tunnel_pair_layout import approach_lengths, upper_routes

TRAM_BODY_HEIGHT_M = 3.65
TRAM_COLLECTOR_ENVELOPE_M = 0.55
TRAM_OVERHEAD_FIXTURE_SPACE_M = 0.20
SHELL_CLEARANCE_M = (
    TRAM_BODY_HEIGHT_M
    + TRAM_COLLECTOR_ENVELOPE_M
    + TRAM_OVERHEAD_FIXTURE_SPACE_M
    + RAIL_HEAD_RISE_M
)
RAMP_REACH_M = (SHELL_CLEARANCE_M + LINING_DEPTH) / TRAM_GRADE_LIMIT


@dataclass(frozen=True, slots=True)
class TramTunnel:
    bore: TerrainTunnel
    tracks: tuple[shapely.LineString, ...]
    guard_exclusion: shapely.Geometry
    overhead_tracks: tuple[shapely.LineString, ...]
    luminaires: tuple[TunnelLuminaire, ...]


@dataclass(frozen=True, slots=True)
class TramCourse:
    axis: shapely.LineString
    leads: tuple[shapely.LineString, shapely.LineString]
    overhead: bool
    lit: bool


def _groups(courses):
    axes = [course.axis for course in courses]
    neighbours = [[] for _ in axes]
    index = shapely.STRtree(axes)
    for i, j in zip(*index.query(axes, "dwithin", 2 * TRACK_ENVELOPE_M), strict=True):
        if i >= j:
            continue
        a, b = axes[i], axes[j]
        if (
            a.distance(b) >= TRAM_BODY_WIDTH_M
            and a.hausdorff_distance(b) <= 2 * TRACK_ENVELOPE_M
        ):
            neighbours[i].append(j)
            neighbours[j].append(i)
    used = set()
    for i, course in enumerate(courses):
        if i in used:
            continue
        group = [course]
        if len(neighbours[i]) == 1:
            [peer] = neighbours[i]
            if neighbours[peer] == [i]:
                other = courses[peer]
                ends = np.asarray(course.axis.coords)[[0, -1]]
                matches = np.asarray(other.axis.coords)[[0, -1]]
                if np.sum((ends - matches[::-1]) ** 2) < np.sum((ends - matches) ** 2):
                    other = replace(
                        other, axis=shapely.reverse(other.axis), leads=other.leads[::-1]
                    )
                group.append(other)
                used.add(peer)
        yield tuple(group)


def _shared_section(group, lengths):
    legs = [
        (
            substring(course.leads[0], 0, lengths[0]),
            course.axis,
            substring(course.leads[1], 0, lengths[1]),
        )
        for course in group
    ]
    routes = [(shapely.reverse(a), axis, b) for a, axis, b in legs]
    matched = []
    widths = []
    for pieces in zip(*routes, strict=True):
        count = (
            int(np.ceil(max(piece.length for piece in pieces) / (TRACK_ENVELOPE_M / 2)))
            + 1
        )
        tracks = [
            shapely.get_coordinates(
                shapely.line_interpolate_point(
                    piece,
                    np.linspace(0.0, piece.length, count),
                )
            )
            for piece in pieces
        ]
        matched.append(np.mean(tracks, axis=0))
        widths.append(np.linalg.norm(tracks[-1] - tracks[0], axis=1) + TRACK_ENVELOPE_M)
    centres = np.vstack((matched[0], matched[1][1:], matched[2][1:]))
    track_widths = np.concatenate((widths[0], widths[1][1:], widths[2][1:]))
    stations = np.r_[0.0, np.linalg.norm(np.diff(centres, axis=0), axis=1).cumsum()]
    start = len(matched[0]) - 1
    end = start + len(matched[1]) - 1
    tracks = []
    for course in group:
        axis = course.axis
        a, b = course.leads
        start_lead = substring(a, min(a.length, lengths[0] + TRACK_ENVELOPE_M), 0)
        end_lead = substring(b, 0, min(b.length, lengths[1] + TRACK_ENVELOPE_M))
        tracks.append(
            shapely.LineString(
                [
                    *start_lead.coords,
                    *list(axis.coords)[1:],
                    *list(end_lead.coords)[1:],
                ]
            )
        )
    return (
        shapely.LineString(centres),
        (stations[start], stations[end]),
        (stations, track_widths),
        tuple(tracks),
    )


def _ramp_trials(group, protected, extent):
    limits = []
    for leads in zip(*(course.leads for course in group), strict=True):
        lengths = [
            approach_lengths(lead, TRACK_ENVELOPE_M, RAMP_REACH_M, protected, extent)
            for lead in leads
        ]
        if any(len(values) == 0 for values in lengths):
            return
        limit = min(values[-1] for values in lengths)
        if limit <= TRACK_ENVELOPE_M:
            return
        fractions = (
            (0.75, 0.94, 1.0, 0.58)
            if limit < 0.8 * RAMP_REACH_M
            else (0.94, 1.0, 0.75, 0.58)
        )
        limits.append(
            tuple(
                dict.fromkeys(np.minimum(limit, np.rint(limit * np.array(fractions))))
            )
        )
    yield from product(*limits)


def _fits_running_rails(bore, tracks):
    courses = [track.intersection(bore.footprint) for track in tracks]
    if any(course.geom_type != "LineString" or course.is_empty for course in courses):
        return False
    if len(courses) == 2 and courses[0].distance(courses[1]) < TRAM_BODY_WIDTH_M:
        return False
    vertices = bore.points.reshape(-1, 3)
    xy = vertices[:, :2]
    index = shapely.STRtree(shapely.polygons(xy[bore.faces]))
    grade = _face_gradients(xy, bore.faces, vertices[:, 2])
    for track in tracks:
        for offset in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
            curve = shapely.offset_curve(
                track, offset, join_style="round"
            ).intersection(bore.footprint)
            if curve.geom_type != "LineString" or curve.is_empty:
                return False
            coords = np.asarray(curve.coords)
            edges = np.stack((coords[:-1], coords[1:]), axis=1)
            directions = edges[:, 1] - edges[:, 0]
            lengths = np.linalg.norm(directions, axis=1)
            valid = lengths > 1e-7
            segments = shapely.linestrings(edges[valid])
            course, face = index.query(segments, "intersects")
            shared = shapely.intersection(segments[course], index.geometries[face])
            covered = shapely.length(shared) > 1e-7
            if not covered.any():
                return False
            unit = directions[valid] / lengths[valid, None]
            slope = np.einsum("ij,ij->i", grade[face[covered]], unit[course[covered]])
            if np.any(abs(slope) > TRAM_GRADE_LIMIT + GRADE_TOLERANCE):
                return False
            support = shapely.union_all(shared[covered])
            if not support.buffer(CONTACT_TOLERANCE_M).covers(curve):
                return False
    return True


def plan_tram_tunnels(
    graph,
    project,
    features,
    extent,
    structures,
    occupied,
    fixed_tracks,
    vertices,
    quads,
    height,
):
    if not any(
        portal.structure.domain[0] == "tram" and portal.structure.domain[2] == "tunnel"
        for portal in graph.portals
    ):
        return ()
    surface = tuple(surface_rail_courses(graph, project, kind="transit", mode="tram"))
    excluded, unlit = set(), set()
    for path in graph.paths:
        if path.attributes.domain[0] != "tram":
            continue
        tags = dict(path.attributes.tags)
        if not permits_overhead(tags.get("electrified")):
            excluded.add(path.source[1])
        if tags.get("lit") == "no":
            unlit.add(path.source[1])
    courses = [
        TramCourse(axis, leads, ways.isdisjoint(excluded), ways.isdisjoint(unlit))
        for axis, leads, ways in tunnel_rail_courses(
            graph, project, surface, mode="tram"
        )
        if extent.covers(axis)
    ]
    if not courses:
        return ()
    above = [row for row in features if row[2].get("subclass") != "tram"]
    upper, guides, stationary, _ = upper_routes(above, extent, set())
    protected = shapely.union_all((*upper, *structures))
    occupied = shapely.union_all(occupied)
    frozen = shapely.union_all(
        (occupied, *fixed_tracks, *structures, *stationary, extent.boundary)
    )
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
    ground = GroundSections(vertices, quads, height, ())
    products = []
    for group in _groups(courses):
        owned = shapely.union_all(
            [lead for course in group for lead in course.leads]
        ).buffer(1e-6)
        nearby = [
            axis.intersection(extent).difference(owned)
            for _, axis in surface
            if axis.intersects(extent)
        ]
        other_tracks = shapely.union_all(
            shapely.buffer(nearby, TRAM_BED_WIDTH_M / 2, cap_style="flat")
        )
        kept_cover = protected.union(other_tracks)
        for lengths in _ramp_trials(group, kept_cover, extent):
            axis, stations, widths, tracks = _shared_section(group, lengths)
            if not axis.is_simple or not all(line.is_simple for line in tracks):
                continue
            section = prepare_tunnel(
                axis,
                widths[1].max(),
                stations,
                extent,
                kept_cover,
                occupied,
                terrain,
                ground,
                height,
                (vertices, faces),
                width_profile=widths,
            )
            if section is None:
                continue
            system = floor_constraints(
                section,
                grade=TRAM_GRADE_LIMIT,
                clearance=(SHELL_CLEARANCE_M, SHELL_CLEARANCE_M),
            )
            solved = fit_shared_terrain(
                (section,),
                (system,),
                terrain,
                vertices,
                faces,
                frozen.union(other_tracks),
                guides,
                allow_minimum=False,
            )
            if solved is None:
                continue
            (floor,), clearance, lift = solved
            displacement = np.zeros(len(vertices))
            displacement[lift.vertices] = lift.displacement
            bore = tunnel_surface(section, floor, clearance, displacement, lift)
            if bore is None or bore.openings.intersection(kept_cover).area > 1e-6:
                continue
            if not all(
                bore.footprint.covers(
                    course.axis.buffer(TRACK_ENVELOPE_M / 2, cap_style="flat")
                )
                for course in group
            ) or not _fits_running_rails(bore, tracks):
                continue
            overhead = tuple(
                track
                for track, course in zip(tracks, group, strict=True)
                if course.overhead
            )
            fixtures = (
                tram_luminaires(bore, len(tracks) == 1)
                if all(course.lit for course in group)
                else ()
            )
            products.append(
                TramTunnel(bore, tracks, kept_cover.union(frozen), overhead, fixtures)
            )
            vertices[lift.vertices, 2] += lift.displacement
            occupied = occupied.union(bore.footprint)
            frozen = frozen.union(bore.footprint)
            break
    return tuple(products)


def draw_tram_tunnel(meshes, tunnel, height):
    bore = tunnel.bore
    draw_terrain_tunnel(meshes, bore, height, floor_material=None)
    draw_tunnel_approach_guards(meshes, bore, height, tunnel.guard_exclusion)
    draw_tunnel_luminaires(meshes, tunnel.luminaires)
    contact = TRAM_BODY_HEIGHT_M + TRAM_COLLECTOR_ENVELOPE_M + RAIL_HEAD_RISE_M
    fitted = draw_tram_overhead(meshes, bore, tunnel.overhead_tracks, contact)
    draw_tram_ramp_wires(meshes, tunnel, fitted, height, contact)
    heads, slots = tram_rail_regions(tunnel.tracks, bore.footprint)
    slab = bore.footprint.difference(shapely.union_all((heads, slots)), grid_size=1e-6)
    ground = bore.points.reshape(-1, 3)[bore.faces]
    triangles = shapely.polygons(ground[:, :, :2])
    for material, area in (
        ("tram slab", slab),
        ("tram rail", heads),
        ("tram flangeway", slots),
    ):
        parts, indices = shapely.get_parts(
            shapely.intersection(triangles, area, grid_size=1e-6), return_index=True
        )
        valid = shapely.area(parts) > 1e-10
        if not valid.any():
            continue
        points, faces = project_triangles(
            parts[valid], ground[indices[valid]], corner_tolerance=1e-6
        )
        if material == "tram slab":
            meshes.add(material, points, faces)
        else:
            draw_embedded_tram_surface(meshes, material, points, faces, area)


def tram_tunnel_clearance(tunnels):
    floors = np.concatenate(
        [item.bore.points.reshape(-1, 3)[item.bore.faces] for item in tunnels]
    )
    return ClearanceCut(floors, SHELL_CLEARANCE_M)
