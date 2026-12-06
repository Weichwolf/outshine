"""Guard exposed edges above fitted tunnel approaches and landings."""

import numpy as np
import shapely

from .stair_guards import COMPACT_POST_WIDTH_M, draw_guard_run

RAMP_GUARD_OFFSET_M = 0.07


def draw_tunnel_approach_guards(meshes, bore, height, protected):
    first, last = bore.covered
    if first == 0 and last == len(bore.points) - 1:
        return
    post_radius = np.sqrt(0.5) * COMPACT_POST_WIDTH_M
    protected = protected.union(bore.footprint).buffer(post_radius)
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
    guarded = (np.minimum(drop[:-1], drop[1:]) >= 0.55) & ~shapely.intersects(
        segments, protected
    )
    if not guarded.any():
        return
    inside = inside / np.linalg.norm(inside, axis=1, keepdims=True)
    station = np.r_[0, shapely.length(segments).cumsum()]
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
