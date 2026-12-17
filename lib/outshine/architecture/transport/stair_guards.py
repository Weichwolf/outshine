"""Stone coping, square piers and open iron guards on exposed stair sides."""

from dataclasses import dataclass
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_members import rectangular_member
from outshine.terrain.wall_ground import WallGround

from .guard_walls import EDGE_PROBE_M, site_wall_probes, wall_spans

EDGE_DROP_M = 0.55
END_INSET_M = 0.13
MIN_RUN_M = 0.42
COMPACT_POST_WIDTH_M = 0.08
COMPACT_INSET_M = 0.22
COMPACT_GUARD_HEIGHT_M = 1.02
HANDRAIL_HEIGHT_M = 0.96
HANDRAIL_EXTENSION_M = 0.30
MAX_GUARD_POST_SPACING_M = 1.7
MAX_GUARD_INFILL_SPACING_M = 0.17


@dataclass(frozen=True, slots=True)
class StairGuardSite:
    stairs: tuple
    landings: tuple
    attached: tuple


def exposed_runs(side, exterior, stations):
    runs = []
    for i, (a, b) in enumerate(pairwise(side)):
        line = shapely.LineString([a, b])
        if stations[i + 1] - stations[i] < 1e-6:
            continue
        intervals = []
        for edge in shapely.get_parts(line.intersection(exterior)):
            if edge.geom_type == "LineString" and edge.length > 0.02:
                ends = shapely.get_point(edge, [0, -1])
                distances = shapely.line_locate_point(line, ends)
                intervals.append(tuple(stations[i] + np.sort(distances)))
        for lo, hi in sorted(intervals):
            if runs and lo - runs[-1][-1] < 1e-5:
                runs[-1].append(hi)
            else:
                runs.append([lo, hi])
    return runs


def draw_guard_run(
    meshes,
    knots,
    position,
    transverse,
    stations,
    *,
    compact=False,
    post_seats=None,
    drops=None,
    post_spacing=MAX_GUARD_POST_SPACING_M,
):
    start, end = knots[0], knots[-1]
    length = end - start
    if length < MIN_RUN_M:
        return
    normal = lambda at: np.r_[
        [np.interp(at, stations, weights) for weights in transverse.T], 0.0
    ]
    at = lambda station: np.array(
        [np.interp(station, stations, coord) for coord in position.T]
    )
    post_material = "painted iron" if compact else "stair limestone"
    post_size = COMPACT_POST_WIDTH_M if compact else 0.20
    # Seat the lighter uprights under the continuous grip on ground stairs.
    post_top = COMPACT_GUARD_HEIGHT_M
    if drops is not None:
        # A recessed light housing needs the full compact post width.
        post_size = 0.045 if post_seats is None else COMPACT_POST_WIDTH_M
        post_top = HANDRAIL_HEIGHT_M
    posts = np.linspace(
        start + END_INSET_M,
        end - END_INSET_M,
        max(2, int(np.ceil(length / post_spacing)) + 1),
    )
    protected = np.ones(len(posts) - 1, dtype=bool)
    if drops is not None:
        # End each change of infill at a supporting post. Keep the handrail
        # continuous over the transition to a terrain-backed edge.
        borders = np.r_[start, posts[1:-1], end]
        protected = np.histogram(drops, bins=borders)[0] > 0
        knots = np.union1d(knots, posts[1:-1][np.diff(protected)])
    for a, b in pairwise(knots):
        bay = np.searchsorted(posts[1:-1], (a + b) / 2)
        transverse_at = normal((a + b) / 2)
        for z, width, depth, material in (
            (
                0.045,
                0.05 if compact else 0.16,
                0.07 if compact else 0.29,
                post_material,
            ),
            (0.37, 0.031, 0.028, "painted iron"),
            (HANDRAIL_HEIGHT_M, 0.064, 0.039, "painted iron"),
        ):
            if z < HANDRAIL_HEIGHT_M and not protected[bay]:
                continue
            rise = np.array([0.0, 0.0, z])
            rectangular_member(
                meshes,
                at(a) + rise,
                at(b) + rise,
                transverse_at,
                width,
                depth,
                material,
            )
    for station in posts:
        p, transverse_at = at(station), normal(station)
        rectangular_member(
            meshes,
            p - [0, 0, 0.09],
            p + [0, 0, post_top],
            transverse_at,
            post_size,
            post_size if compact else 0.22,
            post_material,
        )
        if post_seats is not None:
            post_seats.append((p, transverse_at))
        if not compact:
            rectangular_member(
                meshes,
                p + [0, 0, 1.01],
                p + [0, 0, 1.08],
                transverse_at,
                0.24,
                0.25,
                post_material,
            )
    for bay, (lo, hi) in enumerate(pairwise(posts)):
        if not protected[bay]:
            continue
        balusters = np.linspace(
            lo, hi, int(np.ceil((hi - lo) / MAX_GUARD_INFILL_SPACING_M)) + 1
        )[1:-1]
        for station in balusters:
            p = at(station)
            rectangular_member(
                meshes,
                p + [0, 0, 0.37],
                p + [0, 0, HANDRAIL_HEIGHT_M],
                normal(station),
                0.019,
                0.019,
                "painted iron",
            )


def draw_enclosed_stair_handrail(
    meshes, edge, inward, profile, *, inset, post_spacing, post_seats=None
):
    """Provide a continuous grip inside a shaft whose walls already prevent falls."""
    inward = inward / np.linalg.norm(inward, axis=1, keepdims=True)
    stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(edge, axis=0), axis=1))]
    start, end = END_INSET_M, stations[-1] - END_INSET_M
    knots = stations[(stations > start) & (stations < end)]
    draw_guard_run(
        meshes,
        np.r_[start, knots, end],
        np.c_[edge + inset * inward, profile],
        inward,
        stations,
        compact=True,
        drops=np.empty(0),
        post_spacing=post_spacing,
        post_seats=post_seats,
    )


def _open_stair_edges(stair, exterior, walls):
    """Keep exposed edges on either side, including gaps in a partial wall."""
    sides = stair.sections.transpose(1, 0, 2)
    for side, other in zip(sides, sides[::-1], strict=True):
        edges = np.empty((len(stair.heights), 2, 3))
        edges[:, :, :2] = np.stack((side[:-1], side[1:]), axis=1)
        edges[:, :, 2] = stair.heights[:, None]
        inward = other - side
        spans = wall_spans(edges, np.stack((inward[:-1], inward[1:]), axis=1), walls)
        if not spans.is_empty:
            exterior = exterior.difference(spans.buffer(4e-6))
    return exterior


def _drop_stations(stair, side, inward, stations, ground):
    # Evaluate the actual tread level, including the high side of each riser.
    lengths = np.diff(stations)
    counts = np.maximum(1, np.ceil(lengths / EDGE_PROBE_M).astype(int))
    owner = np.repeat(np.arange(len(counts)), counts)
    fraction = (
        np.arange(len(owner)) - np.repeat(counts.cumsum() - counts, counts) + 0.5
    ) / counts[owner]
    edge = side[owner] + fraction[:, None] * np.diff(side, axis=0)[owner]
    direction = inward[owner] + fraction[:, None] * np.diff(inward, axis=0)[owner]
    direction /= np.linalg.norm(direction, axis=1, keepdims=True)
    levels = ground.heights(edge - EDGE_PROBE_M * direction)
    exposed = ~np.isfinite(levels) | (stair.heights[owner] - levels >= EDGE_DROP_M)
    return (stations[owner] + fraction * lengths[owner])[exposed]


def _draw_stair_sides(
    meshes,
    stair,
    exterior,
    *,
    compact=False,
    inset=None,
    post_seats=None,
    ground=None,
    sides=(0, 1),
    post_spacing=MAX_GUARD_POST_SPACING_M,
):
    z = np.r_[
        stair.heights[0],
        (stair.heights[:-1] + stair.heights[1:]) / 2,
        stair.heights[-1],
    ]
    if ground is not None:
        compact = True
    if inset is None:
        inset = COMPACT_INSET_M if compact else 0.14
        if ground is not None:
            width = np.linalg.norm(np.diff(stair.sections[0], axis=0))
            inset = min(
                inset, max(0.06, (width - PASSAGE_WIDTH_M) / 2 - COMPACT_POST_WIDTH_M)
            )
    for side_index in sides:
        side = stair.sections[:, side_index]
        opposite = stair.sections[:, 1 - side_index]
        inward = opposite - side
        inward /= np.linalg.norm(inward, axis=1, keepdims=True)
        stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(side, axis=0), axis=1))]
        position = np.c_[side + inset * inward, z]
        drops = (
            None
            if ground is None
            else _drop_stations(stair, side, inward, stations, ground)
        )
        risers = stations[1:-1][np.diff(stair.heights) != 0]
        for knots in exposed_runs(side, exterior, stations):
            lo, hi = knots[0], knots[-1]
            if hi - lo < MIN_RUN_M:
                continue
            # Keep end caps and rails inside the tread at oblique landings.
            lo = max(lo, END_INSET_M)
            hi = min(hi, stations[-1] - END_INSET_M)
            if drops is not None:
                # A terminal tread can include a whole approach or a junction.
                # Extend the grip past the flight and protect every exposed bay.
                hazards = np.r_[risers if len(risers) >= 3 else [], drops]
                hazards = hazards[(hazards >= knots[0]) & (hazards <= knots[-1])]
                if not len(hazards):
                    continue
                lo = max(lo, min(hi - MIN_RUN_M, hazards.min() - HANDRAIL_EXTENSION_M))
                hi = min(hi, max(lo + MIN_RUN_M, hazards.max() + HANDRAIL_EXTENSION_M))
            if hi - lo >= MIN_RUN_M:
                knots = [lo, *(k for k in knots[1:-1] if lo < k < hi), hi]
            elif ground is not None:
                continue
            elif compact:
                return False
            draw_guard_run(
                meshes,
                knots,
                position,
                inward,
                stations,
                compact=compact,
                drops=drops,
                post_spacing=post_spacing,
                post_seats=None if post_seats is None else post_seats[side_index],
            )
    return True


def _fit_guard_clearance(meshes, stair, exterior, clearance):
    def candidate(**options):
        parts = []
        sink = SimpleNamespace(add=lambda *part: parts.append(part))
        return parts if _draw_stair_sides(sink, stair, exterior, **options) else None

    def obstructs(parts):
        return any(clearance.intersects_surface(v, f) for _, v, f in parts)

    width = np.linalg.norm(stair.sections[:, 1] - stair.sections[:, 0], axis=1).min()
    limit = (width - PASSAGE_WIDTH_M - COMPACT_POST_WIDTH_M) / 2
    standard = candidate()
    if limit >= COMPACT_INSET_M and not obstructs(standard):
        for part in standard:
            meshes.add(*part)
        return

    # Shift each rail independently, stopping at the central walking corridor.
    start = max(COMPACT_POST_WIDTH_M / 2, min(COMPACT_INSET_M, limit))
    steps = max(0, int(np.ceil((limit - start) / COMPACT_POST_WIDTH_M)))
    for side in (0, 1):
        fallback = None
        for inset in np.linspace(start, limit, steps + 1):
            parts = candidate(compact=True, sides=(side,), inset=inset)
            if parts is None:
                break
            if fallback is None:
                fallback = parts
            if not obstructs(parts):
                fallback = parts
                break
        # An irreconcilable overlap must not remove protection at a drop.
        if fallback is None:
            fallback = candidate(sides=(side,))
        for part in fallback:
            meshes.add(*part)


def draw_stair_guards(
    meshes,
    stairs,
    landings,
    attached=(),
    *,
    keep_clear=(),
    headroom=2.4,
    compact=False,
    inset=None,
    post_seats=None,
    post_spacing=MAX_GUARD_POST_SPACING_M,
    ground_stairs=(),
    wall_ground=None,
    walls=None,
):
    if not stairs:
        return
    boundaries = shapely.STRtree([p.footprint for p in [*stairs, *landings]])
    contacts = shapely.STRtree(attached)
    clearances = shapely.STRtree([floor.footprint for floor in keep_clear])
    grounded = {id(stair) for stair in ground_stairs}
    if walls is None:
        walls = site_wall_probes(meshes, stairs)
    for stair in stairs:
        on_ground = id(stair) in grounded
        if not on_ground and abs(stair.heights[-1] - stair.heights[0]) < 0.50:
            continue
        # Remote polygons can change the precision of a global overlay and
        # hence move an unrelated rail end. Only joining surfaces open a side.
        adjacent = boundaries.query(stair.footprint, "dwithin", 4e-6)
        outline = shapely.union_all(boundaries.geometries[np.sort(adjacent)])
        exterior = outline.boundary.buffer(2e-6, quad_segs=1)
        edges = contacts.query(stair.footprint, "dwithin", 4e-6)
        if len(edges):
            joins = shapely.union_all(contacts.geometries[np.sort(edges)])
            exterior = exterior.difference(joins.buffer(2e-6))
        exterior = _open_stair_edges(stair, exterior, walls)
        nearby = clearances.query(stair.footprint.buffer(0.1), "intersects")
        if not len(nearby):
            ground = None
            if on_ground:
                ground = wall_ground or WallGround.cropped(
                    meshes, stair.footprint.buffer(2 * EDGE_PROBE_M).bounds
                )
            sides = ([], []) if post_seats is not None else None
            _draw_stair_sides(
                meshes,
                stair,
                exterior,
                compact=compact,
                inset=inset,
                post_seats=sides,
                post_spacing=post_spacing,
                ground=ground,
            )
            if sides is not None:
                post_seats.extend(sides[0] or sides[1])
            continue
        panels = [keep_clear[i].surface.mesh for i in nearby]
        floor = np.concatenate([m.vertices[m.triangles] for m in panels])
        _fit_guard_clearance(meshes, stair, exterior, ClearanceCut(floor, headroom))
