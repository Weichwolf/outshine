"""Lay continuous stone guards along stepped water crossings."""

import numpy as np
import shapely
from shapely.affinity import affine_transform

from outshine.architecture.transport.stepped_bridge import (
    RAMP_RAIL_RADIUS_M,
    bridge_frame,
    local_deck,
    ramp_footprints,
)

BALUSTRADE_STONE = "balustrade limestone"
WIDTH_M = 0.18
PLINTH_TOP_M = 0.16
CAP_BOTTOM_M = 0.82
CAP_TOP_M = 0.94


def _ramp_reservation(outline, span, steps):
    frame = bridge_frame(span)
    deck = local_deck(outline, span, frame)
    ramps = ramp_footprints(deck, steps)
    if not ramps:
        return shapely.Polygon()
    left, right = ramps[0].bounds[1::2]
    start, end = deck.bounds[::2]
    rail_space = 2 * RAMP_RAIL_RADIUS_M
    lane = shapely.box(start, left - rail_space, end, right + rail_space)
    return affine_transform(lane, np.r_[frame.T.ravel(), span.origin])


def stone_guard_runs(edges, outline, span, steps):
    chains = shapely.get_parts(
        shapely.line_merge(shapely.MultiLineString(edges), directed=True)
    )
    reserved = _ramp_reservation(outline, span, steps)
    runs = []
    for chain in chains:
        if chain.geom_type != "LineString" or chain.length < WIDTH_M:
            continue
        band = chain.buffer(
            WIDTH_M, single_sided=True, join_style="mitre"
        ).intersection(outline)
        center = shapely.offset_curve(chain, WIDTH_M / 2, join_style="mitre")
        if (
            band.is_empty
            or center.geom_type != "LineString"
            or band.intersection(reserved).area > 1e-8
        ):
            return ()
        vertices, indices = _balusters(center, span, steps)
        bases = shapely.polygons(vertices.reshape(-1, 16, 3)[:, :4, :2])
        if not shapely.covers(band.buffer(2e-6), bases).all():
            return ()
        runs.append((band, vertices, indices))
    return runs


def _balusters(center, span, steps):
    bays = max(1, int(np.ceil(center.length / 2.4)))
    pitch = center.length / (bays * 9)
    distances = (np.arange(bays * 9) + 0.5) * pitch
    xy = shapely.get_coordinates(shapely.line_interpolate_point(center, distances))
    a, b = [
        shapely.get_coordinates(shapely.line_interpolate_point(center, distances + d))
        for d in (-pitch / 8, pitch / 8)
    ]
    forward = b - a
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    across = forward[:, ::-1] * [-1.0, 1.0]
    pier = np.arange(len(xy)) % 9 == 0
    length = np.where(pier, min(0.21, pitch * 0.8), min(0.12, pitch * 0.55))
    width = np.where(pier, 0.155, 0.115)
    shape = np.where(pier[:, None], 1.0, [1.0, 0.63, 0.69, 1.0])
    height = np.array([PLINTH_TOP_M - 0.02, 0.32, 0.64, CAP_BOTTOM_M + 0.02])
    signs = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    basis = (
        signs[:, 0][None, :, None] * (forward * length[:, None])[:, None, :]
        + signs[:, 1][None, :, None] * (across * width[:, None])[:, None, :]
    )
    points = xy[:, None, None, :] + 0.5 * basis[:, None, :, :] * shape[:, :, None, None]
    z = steps.elevation((points - span.origin) @ span.direction) + height[None, :, None]
    rings = np.arange(12).reshape(3, 4)
    next_corner = np.roll(rings, -1, axis=1)
    faces = np.stack(
        (rings, next_corner, next_corner + 4, rings, next_corner + 4, rings + 4),
        axis=-1,
    )
    vertices = np.concatenate((points, z[..., None]), axis=-1).reshape(-1, 3)
    indices = (faces.ravel()[None] + 16 * np.arange(len(xy))[:, None]).reshape(-1, 3)
    return vertices, indices
