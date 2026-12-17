"""Guard exposed edges above fitted tunnel approaches and landings."""

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .stair_guards import (
    COMPACT_GUARD_HEIGHT_M,
    COMPACT_POST_WIDTH_M,
    MAX_GUARD_POST_SPACING_M,
    draw_guard_run,
)

RAMP_GUARD_OFFSET_M = 0.07
RETAINING_GUARD_DROP_M = 0.55
_COMPACT_POST_RADIUS_M = np.sqrt(0.5) * COMPACT_POST_WIDTH_M
_GUARD_MITRE_LIMIT = 5.0
RECESSED_GUARD_REACH_M = (
    RAMP_GUARD_OFFSET_M * _GUARD_MITRE_LIMIT + _COMPACT_POST_RADIUS_M
)


def draw_tunnel_approach_guards(meshes, bore, height, protected):
    first, last = bore.covered
    if first == 0 and last == len(bore.points) - 1:
        return
    protected = protected.union(bore.footprint).buffer(_COMPACT_POST_RADIUS_M)
    for ramp in (bore.points[: first + 1], bore.points[last:]):
        if len(ramp) < 2:
            continue
        for side, other in ((0, -1), (-1, 0)):
            edge, opposite = ramp[:, side], ramp[:, other]
            inward = opposite[:, :2] - edge[:, :2]
            inward /= np.linalg.norm(inward, axis=1, keepdims=True)
            rim = edge[:, :2] - RAMP_GUARD_OFFSET_M * inward
            draw_retaining_edge_guards(
                meshes,
                rim,
                height(rim),
                edge[:, 2],
                inward,
                protected,
                compact=True,
            )


def draw_retaining_edge_guards(
    meshes, edge, z, low, inside, protected, *, compact=False
):
    drop = z - low
    segments = shapely.linestrings(np.stack((edge[:-1], edge[1:]), axis=1))
    guarded = (
        np.minimum(drop[:-1], drop[1:]) >= RETAINING_GUARD_DROP_M
    ) & ~shapely.intersects(segments, protected)
    _draw_guard_segments(meshes, edge, z, inside, guarded, compact=compact)


def _draw_guard_segments(meshes, edge, z, inside, guarded, *, compact):
    if not guarded.any():
        return
    inside = inside / np.linalg.norm(inside, axis=1, keepdims=True)
    station = np.r_[0, np.linalg.norm(np.diff(edge, axis=0), axis=1).cumsum()]
    starts = np.flatnonzero(guarded & ~np.r_[False, guarded[:-1]])
    stops = np.flatnonzero(guarded & ~np.r_[guarded[1:], False]) + 1
    for start, stop in zip(starts, stops, strict=True):
        draw_guard_run(
            meshes,
            station[start : stop + 1],
            np.c_[edge, z],
            inside,
            station,
            compact=compact,
        )


def _crest_links(segments):
    """Share guard knots across independently clipped, overlapping wall panels."""
    # A tenth of a millimetre is below the joint scale of the metalwork.
    joint = 0.0001
    points, indices = np.unique(segments.reshape(-1, 3), axis=0, return_inverse=True)
    tree = cKDTree(points)
    owner = np.arange(len(points))
    for i, j in sorted(tree.query_pairs(joint)):
        if owner[i] == i and owner[j] == j:
            owner[j] = i
    links = owner[indices.reshape(-1, 2)]
    links = links[links[:, 0] != links[:, 1]]
    if not len(links):
        return points, links
    # Split a long panel at the knots of any shorter coincident panels.
    nodes = np.unique(links)
    lines = shapely.linestrings(points[links, :2])
    rows, hits = shapely.STRtree(shapely.points(points[nodes, :2])).query(
        lines, "dwithin", distance=joint
    )
    hits = nodes[hits]
    start = points[links[rows, 0]]
    delta = points[links[rows, 1]] - start
    offset = points[hits] - start
    fraction = np.sum(offset * delta, axis=1) / np.sum(delta**2, axis=1)
    near = (fraction >= 0) & (fraction <= 1)
    near &= np.linalg.norm(offset - fraction[:, None] * delta, axis=1) <= joint
    order = np.lexsort((fraction, rows))
    order = order[near[order]]
    knots = hits[order]
    parts = np.column_stack((knots[:-1], knots[1:]))[np.diff(rows[order]) == 0]
    return points, np.unique(parts, axis=0)


def _crest_runs(segments):
    """Join directed edges only at one-to-one connections in three dimensions."""
    if len(segments) < 2:
        return shapely.linestrings(segments)
    points, links = _crest_links(segments)
    start, end = links.T
    through = (np.bincount(start, minlength=len(points)) == 1) & (
        np.bincount(end, minlength=len(points)) == 1
    )
    following = np.empty(len(points), dtype=int)
    following[start] = np.arange(len(start))
    used = np.zeros(len(start), dtype=bool)
    runs = []
    # Trace open chains from their terminals before closing the remaining rings.
    for i in np.r_[np.flatnonzero(~through[start]), np.arange(len(start))]:
        if used[i]:
            continue
        chain = [start[i]]
        while not used[i]:
            used[i] = True
            chain.append(end[i])
            if not through[end[i]]:
                break
            i = following[end[i]]
        runs.append(shapely.LineString(points[chain]))
    return np.asarray(runs, dtype=object)


def exposed_wall_crests(tread, crest, footprint):
    drop = crest[:, :, 2] - tread[:, :, 2] - RETAINING_GUARD_DROP_M
    falls = drop.max(axis=1) >= 0
    crest, drop = crest[falls].copy(), drop[falls]
    cut = drop.min(axis=1) < 0
    fraction = drop[cut, 0] / (drop[cut, 0] - drop[cut, 1])
    cut_points = crest[cut, 0] + fraction[:, None] * (crest[cut, 1] - crest[cut, 0])
    crest[cut, (drop[cut, 1] < 0).astype(int)] = cut_points
    delta = crest[:, 1, :2] - crest[:, 0, :2]
    length = np.linalg.norm(delta, axis=1)
    valid = length > 1e-6
    crest, delta = crest[valid], delta[valid] / length[valid, None]
    right = delta[:, ::-1] * [1, -1]
    centre = crest[:, :, :2].mean(axis=1)
    distance = 0.5 * RAMP_GUARD_OFFSET_M
    inside_left = shapely.contains_xy(footprint, *(centre - right * distance).T)
    inside_right = shapely.contains_xy(footprint, *(centre + right * distance).T)
    crest[inside_right] = crest[inside_right, ::-1]
    return _crest_runs(crest[inside_left ^ inside_right])


def _guard_profile(part, run, height, soffit):
    xy = shapely.get_coordinates(part)
    points = shapely.points(xy)
    station = shapely.line_locate_point(run, points)
    rim = shapely.get_coordinates(
        shapely.line_interpolate_point(run, station), include_z=True
    )[:, 2]
    seat = height(xy)
    anchored = abs(seat - rim) <= _COMPACT_POST_RADIUS_M
    guarded = anchored[:-1] & anchored[1:]
    z = np.maximum(rim, seat)
    if soffit is not None:
        candidates = np.flatnonzero(guarded)
        edges = shapely.linestrings(
            np.stack((xy[candidates], xy[candidates + 1]), axis=1)
        )
        bands = shapely.buffer(edges, _COMPACT_POST_RADIUS_M, cap_style="square")
        top = np.maximum(z[candidates], z[candidates + 1]) + COMPACT_GUARD_HEIGHT_M
        guarded[candidates] = np.fromiter(
            (
                soffit(band) > high + CONTACT_TOLERANCE_M
                for band, high in zip(bands, top, strict=True)
            ),
            bool,
            count=len(candidates),
        )
    return xy, z, guarded


def draw_recessed_walk_guards(
    meshes, tread, crest, footprint, openings, obstacles, height, *, soffit=None
):
    radius = _COMPACT_POST_RADIUS_M
    protected = (
        footprint.union(obstacles)
        .buffer(radius)
        .union(openings.buffer(radius + RAMP_GUARD_OFFSET_M))
    )
    for run in exposed_wall_crests(tread, crest, footprint):
        shifted = shapely.offset_curve(
            run,
            -RAMP_GUARD_OFFSET_M,
            join_style="mitre",
            mitre_limit=_GUARD_MITRE_LIMIT,
        )
        for part in shapely.get_parts(shifted.difference(protected)):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            xy, z, guarded = _guard_profile(part, run, height, soffit)
            delta = np.diff(xy, axis=0)
            length = np.linalg.norm(delta, axis=1)
            if (
                soffit is not None
                and (~guarded & (length > MAX_GUARD_POST_SPACING_M)).any()
            ):
                part = shapely.segmentize(part, MAX_GUARD_POST_SPACING_M)
                xy, z, guarded = _guard_profile(part, run, height, soffit)
                delta = np.diff(xy, axis=0)
                length = np.linalg.norm(delta, axis=1)
            inward = delta[:, ::-1] * [-1, 1] / length[:, None]
            inward = np.vstack((inward[0], inward[:-1] + inward[1:], inward[-1]))
            _draw_guard_segments(
                meshes,
                xy,
                z,
                inward,
                guarded,
                compact=True,
            )
