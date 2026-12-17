"""Protect both sides of fitted cuts and fills without narrowing the tread."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, incident_triangles
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.water.shore_grade import (
    NATURAL_BANK_GRADE,
    SHORE_REACH_M,
    STEEP_BANK_CONTACT_M,
)

from .bridges import GUARD_BAR_WIDTH_M, GUARD_POST_HALF_WIDTH_M, retaining_edge_guards
from .guard_walls import site_wall_probes, wall_spans
from .road_grade_contacts import pavement_edge_profile, surface_index
from .stair_guards import COMPACT_POST_WIDTH_M, END_INSET_M, MIN_RUN_M
from .tunnel_guards import (
    RAMP_GUARD_OFFSET_M,
    RETAINING_GUARD_DROP_M,
    draw_recessed_walk_guards,
    exposed_wall_crests,
)

_SIDE_GUARD_REACH_M = max(GUARD_BAR_WIDTH_M, GUARD_POST_HALF_WIDTH_M)


@dataclass(frozen=True, slots=True)
class WalkGuardSite:
    footprint: shapely.Geometry
    ports: shapely.Geometry
    occupied: shapely.Geometry
    sections: tuple[tuple[np.ndarray, np.ndarray], ...]


@dataclass(frozen=True, slots=True)
class RetainedWalkEdge:
    footprint: shapely.Geometry
    runs: tuple[shapely.LineString, ...]


def platform_guard_site(platform, sections):
    """Keep boarding fronts and stair mouths open on raised platform walks."""
    drops = []
    for deck, ground in sections:
        raised = (deck[..., 2] - ground[..., 2]).max(axis=1) >= RETAINING_GUARD_DROP_M
        if raised.any():
            drops.append((deck[raised], ground[raised, :, 2]))
    if not drops:
        return None
    ports = shapely.union_all(
        [
            *platform.boarding_edges,
            *(shapely.LineString(landing.edge) for landing in platform.landings),
        ]
    )
    return WalkGuardSite(platform.footprint, ports, shapely.Polygon(), tuple(drops))


def stair_walk_edges(walls, walks):
    """Protect the upper walk only where it shares a fitted stair wall in XYZ."""
    if not walls:
        return
    crest = np.concatenate([rim for rim, _ in walls])
    heights = np.repeat([z for _, z in walls], [len(rim) for rim, _ in walls])
    high = crest[:, :, 2].max(axis=1) - heights >= RETAINING_GUARD_DROP_M
    if not high.any():
        return
    crest = crest[high]
    tread = crest.copy()
    tread[:, :, 2] = heights[high, None]
    adjacent = []
    matched = np.zeros(len(crest), dtype=bool)
    for indices, cells in incident_triangles(crest, walks):
        matched[indices] = True
        adjacent.extend(shapely.polygons(cells[:, :, :2]))
    if adjacent:
        pavement = shapely.union_all(adjacent, grid_size=1e-6)
        runs = exposed_wall_crests(tread[matched], crest[matched], pavement)
        if len(runs):
            return RetainedWalkEdge(pavement, tuple(runs))


def bank_walk_edges(crests, walks, land, crossings):
    """Side-mount guards on exposed retaining faces within a walk's shoulder."""
    if walks.is_empty:
        return
    exposed = []
    blocked = shapely.union_all([deck.footprint for deck in crossings])
    blocked = blocked.buffer(_SIDE_GUARD_REACH_M)
    for crest, level in crests:
        edges = shapely.linestrings(crest[:, :, :2])
        # A wider verge still belongs to the walk where the drop would
        # consume the whole dry run at the natural bank grade.
        rise = (crest[:, :, 2] - level).max(axis=1)
        reach = np.clip(rise / NATURAL_BANK_GRADE, STEEP_BANK_CONTACT_M, SHORE_REACH_M)
        beside = shapely.dwithin(edges, walks, reach)
        beside &= ~shapely.intersects(edges, blocked)
        if not beside.any():
            continue
        links = shapely.shortest_line(edges[beside], walks)
        dry = shapely.length(shapely.difference(links, land)) <= CONTACT_TOLERANCE_M
        selected = np.flatnonzero(beside)[dry]
        if not len(selected):
            continue
        water = crest[selected].copy()
        water[:, :, 2] = level[selected]
        runs = exposed_wall_crests(water, crest[selected], land)
        exposed.extend(run for run in runs if run.length >= MIN_RUN_M)
    if exposed:
        return RetainedWalkEdge(land, tuple(exposed))


def draw_bank_guards(meshes, crests, walks, land, crossings):
    site = bank_walk_edges(crests, walks, land, crossings)
    if site is not None:
        draw_retained_walk_guards(meshes, site, site_wall_probes(meshes, (site,)))


def draw_retained_walk_guards(meshes, site, walls):
    for run in site.runs:
        xyz = np.asarray(run.coords)
        delta = np.diff(xyz[:, :2], axis=0)
        inward = delta[:, ::-1] * [-1, 1]
        inward /= np.linalg.norm(inward, axis=1, keepdims=True)
        spans = wall_spans(
            np.stack((xyz[:-1], xyz[1:]), axis=1),
            np.repeat(inward[:, None], 2, axis=1),
            walls,
        )
        exposed = (
            (run,)
            if spans.is_empty
            else _uncovered_runs(run, spans.buffer(1e-6), 2 * GUARD_POST_HALF_WIDTH_M)
        )
        retaining_edge_guards(meshes, site.footprint, exposed, infill=True)


def _uncovered_runs(edge, protected, minimum=MIN_RUN_M):
    for part in shapely.get_parts(edge.difference(protected)):
        if part.geom_type != "LineString" or part.length < minimum:
            continue
        xy = shapely.get_coordinates(part)
        stations = shapely.line_locate_point(edge, shapely.points(xy))
        run = shapely.LineString(shapely.line_interpolate_point(edge, stations))
        if run.length >= minimum:
            yield shapely.remove_repeated_points(run)


def draw_walk_wall_guards(meshes, site, occupied, height, *, walls=None):
    occupied = site.occupied.union(occupied)
    tread = np.concatenate([edge for edge, _ in site.sections])
    ground = tread.copy()
    ground[..., 2] = np.concatenate([levels for _, levels in site.sections])
    if walls is None:
        walls = site_wall_probes(meshes, (site,))
    crest = np.maximum(tread, ground)
    delta = crest[:, 1, :2] - crest[:, 0, :2]
    left = delta[:, ::-1] * [-1, 1]
    left /= np.maximum(np.linalg.norm(left, axis=1, keepdims=True), 1e-10)
    probe = crest[:, :, :2].mean(axis=1) + 0.5 * RAMP_GUARD_OFFSET_M * left
    left[~shapely.contains_xy(site.footprint, *probe.T)] *= -1

    # A retaining face can continue beneath a neighbouring paved walk.
    # Check the finished surface along the full run, ignoring overhead decks.
    def supported(xy, inward, level):
        outside = xy - RAMP_GUARD_OFFSET_M * inward
        return abs(level - height(outside)) < RETAINING_GUARD_DROP_M

    raised = (tread[..., 2] - ground[..., 2]).max(axis=1) >= RETAINING_GUARD_DROP_M
    if raised.any():
        support = wall_spans(
            tread[raised], np.repeat(left[raised, None], 2, axis=1), supported
        )
        if not support.is_empty:
            occupied = occupied.union(support.buffer(CONTACT_TOLERANCE_M))
    upper = ground[:, :, 2].mean(axis=1) > tread[:, :, 2].mean(axis=1)
    crest[upper, :, :2] -= RAMP_GUARD_OFFSET_M * left[upper, None]
    left[upper] *= -1
    spans = wall_spans(crest, np.repeat(left[:, None], 2, axis=1), walls)
    if not spans.is_empty:
        occupied = occupied.union(spans.buffer(RAMP_GUARD_OFFSET_M))
    protected = occupied.buffer(_SIDE_GUARD_REACH_M).union(
        site.ports.buffer(END_INSET_M)
    )
    draw_recessed_walk_guards(
        meshes, tread, ground, site.footprint, site.ports, occupied, height
    )
    for edge in exposed_wall_crests(ground, tread, site.footprint):
        retaining_edge_guards(
            meshes, site.footprint, _uncovered_runs(edge, protected), infill=True
        )


def service_cut_guards(walls, area, surfaces, occupied):
    """Seat complete uphill guards on soil or reject the deeper cut."""
    if walls is None:
        return []
    tread, heights = walls
    high = heights - tread[:, :, 2] >= RETAINING_GUARD_DROP_M
    if not high.any():
        return []
    crest = tread.copy()
    crest[:, :, 2] = heights
    runs = exposed_wall_crests(tread, crest, area)
    if not len(runs):
        return None
    # Do not silently omit a high edge at a corner or on a short fragment.
    points = shapely.points(crest[high, :2])
    if not shapely.dwithin(points, shapely.union_all(runs), CONTACT_TOLERANCE_M).all():
        return None
    guards = []
    for run in runs:
        edge = shapely.get_coordinates(run)
        delta = edge[-1] - edge[0]
        length = np.linalg.norm(delta)
        if length < MIN_RUN_M or run.length > length + CONTACT_TOLERANCE_M:
            return None
        inward = delta[::-1] * [-1, 1] / length
        line = shapely.LineString(edge[[0, -1]] - RAMP_GUARD_OFFSET_M * inward)
        radius = COMPACT_POST_WIDTH_M / np.sqrt(2)
        band = line.buffer(radius)
        if band.intersects(occupied) or band.intersects(area):
            return None
        cells = []
        for name in SOIL_MATERIALS:
            if name in surfaces:
                v, f = surfaces[name]
                cells.append(v[f[scan_window_faces(v, f, band.bounds)]])
        if not cells:
            return None
        xyz = np.concatenate(cells)
        if (
            not shapely.union_all(shapely.polygons(xyz[:, :, :2]))
            .buffer(CONTACT_TOLERANCE_M)
            .covers(band)
        ):
            return None
        mesh = Mesh(xyz.reshape(-1, 3), np.arange(len(xyz) * 3).reshape(-1, 3))
        profile = pavement_edge_profile(mesh, surface_index(mesh), line)
        if profile is None:
            return None
        position = np.asarray(profile.coords)
        along = delta / length
        stations = (position[:, :2] - position[0, :2]) @ along
        # Check both sets of slope breaks. Between them the difference
        # between the soil seat and the crest is linear.
        rim = (edge - edge[0]) @ along
        if stations[-1] < MIN_RUN_M or np.any(np.diff(rim) <= 0):
            return None
        knots = np.union1d(rim, stations)
        seat = np.interp(knots, stations, position[:, 2])
        top = np.interp(knots, rim, shapely.get_coordinates(run, include_z=True)[:, 2])
        if not np.all(abs(seat - top) <= radius):
            return None
        occupied = occupied.union(band)
        guards.append(
            (
                band,
                (
                    stations,
                    position,
                    np.broadcast_to(inward, (len(position), 2)),
                    stations,
                ),
            )
        )
    return guards
