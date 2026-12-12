"""Stone coping, square piers and open iron guards on exposed stair sides."""

from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_members import rectangular_member

END_INSET_M = 0.13
MIN_RUN_M = 0.42
COMPACT_POST_WIDTH_M = 0.08
COMPACT_GUARD_HEIGHT_M = 1.02
MAX_GUARD_POST_SPACING_M = 1.7
MAX_GUARD_INFILL_SPACING_M = 0.17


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
    meshes, knots, position, transverse, stations, *, compact=False, post_seats=None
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
    for a, b in pairwise(knots):
        transverse_at = normal((a + b) / 2)
        for z, width, depth, material in (
            (
                0.045,
                0.05 if compact else 0.16,
                0.07 if compact else 0.29,
                post_material,
            ),
            (0.37, 0.031, 0.028, "painted iron"),
            (0.96, 0.064, 0.039, "painted iron"),
        ):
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
    posts = np.linspace(
        start + END_INSET_M,
        end - END_INSET_M,
        max(2, int(np.ceil(length / MAX_GUARD_POST_SPACING_M)) + 1),
    )
    for station in posts:
        p, transverse_at = at(station), normal(station)
        rectangular_member(
            meshes,
            p - [0, 0, 0.09],
            p + [0, 0, COMPACT_GUARD_HEIGHT_M],
            transverse_at,
            post_size,
            COMPACT_POST_WIDTH_M if compact else 0.22,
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
    for lo, hi in pairwise(posts):
        balusters = np.linspace(
            lo, hi, int(np.ceil((hi - lo) / MAX_GUARD_INFILL_SPACING_M)) + 1
        )[1:-1]
        for station in balusters:
            p = at(station)
            rectangular_member(
                meshes,
                p + [0, 0, 0.37],
                p + [0, 0, 0.96],
                normal(station),
                0.019,
                0.019,
                "painted iron",
            )


def _draw_stair_sides(
    meshes, stair, exterior, *, compact=False, inset=None, post_seats=None
):
    z = np.r_[
        stair.heights[0],
        (stair.heights[:-1] + stair.heights[1:]) / 2,
        stair.heights[-1],
    ]
    if inset is None:
        inset = 0.22 if compact else 0.14
    for side_index in range(2):
        side = stair.sections[:, side_index]
        opposite = stair.sections[:, 1 - side_index]
        inward = opposite - side
        inward /= np.linalg.norm(inward, axis=1, keepdims=True)
        stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(side, axis=0), axis=1))]
        position = np.c_[side + inset * inward, z]
        for knots in exposed_runs(side, exterior, stations):
            lo, hi = knots[0], knots[-1]
            if hi - lo < MIN_RUN_M:
                continue
            # Keep end caps and rails inside the tread at oblique landings.
            if lo < 2e-6:
                lo += min(END_INSET_M, stations[1] / 2)
            if stations[-1] - hi < 2e-6:
                hi -= min(END_INSET_M, (stations[-1] - stations[-2]) / 2)
            if hi - lo >= MIN_RUN_M:
                knots = [lo, *(k for k in knots[1:-1] if lo < k < hi), hi]
            elif compact:
                return False
            draw_guard_run(
                meshes,
                knots,
                position,
                inward,
                stations,
                compact=compact,
                post_seats=None if post_seats is None else post_seats[side_index],
            )
    return True


def _fit_guard_clearance(meshes, stair, exterior, clearance):
    def candidate(compact):
        parts = []
        sink = SimpleNamespace(add=lambda *part: parts.append(part))
        return (
            parts if _draw_stair_sides(sink, stair, exterior, compact=compact) else ()
        )

    def obstructs(parts):
        return any(clearance.intersects_surface(v, f) for _, v, f in parts)

    standard = candidate(False)
    compact = candidate(True) if obstructs(standard) else ()
    for part in compact if compact and not obstructs(compact) else standard:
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
):
    if not stairs:
        return
    exterior = shapely.union_all([p.footprint for p in [*stairs, *landings]])
    exterior = exterior.boundary.buffer(2e-6, quad_segs=1)
    if attached:
        exterior = exterior.difference(shapely.union_all(attached).buffer(2e-6))
    clearances = shapely.STRtree([floor.footprint for floor in keep_clear])
    for stair in stairs:
        if abs(stair.heights[-1] - stair.heights[0]) < 0.50:
            continue
        nearby = clearances.query(stair.footprint.buffer(0.1), "intersects")
        if not len(nearby):
            sides = ([], []) if post_seats is not None else None
            _draw_stair_sides(
                meshes, stair, exterior, compact=compact, inset=inset, post_seats=sides
            )
            if sides is not None:
                post_seats.extend(sides[0] or sides[1])
            continue
        panels = [keep_clear[i].surface.mesh for i in nearby]
        floor = np.concatenate([m.vertices[m.triangles] for m in panels])
        _fit_guard_clearance(meshes, stair, exterior, ClearanceCut(floor, headroom))
