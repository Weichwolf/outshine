"""Enclose the last stair flight and shelter the exit onto a service roof."""

from itertools import pairwise

import numpy as np
import shapely

from .facade_geometry import members, wall_panel


def draw_stair_head(meshes, centre, axes, deck):
    def box(material, x, y, low, high):
        points, faces = members([x], [y], low, high)
        points[:, :2] = points[:, :2] @ axes + centre
        points[:, 2] += deck
        meshes.add(material, points, faces)

    # The enclosing bay includes the outside landing and the canopy.
    box("street trim", [-2.56, 1.16], [-0.97, 0.97], 0, 0.22)
    ring = np.array(
        [[-2.54, -0.95], [1.14, -0.95], [1.14, 0.95], [-2.54, 0.95], [-2.54, -0.95]]
    )
    for a, b in pairwise(ring @ axes + centre):
        wall_panel(meshes, a, b, deck + 0.22, deck + 2.52, "wall")
    box("roof coping", [-2.65, 1.92], [-1.06, 1.06], 2.52, 2.66)
    box("roof membrane", [-2.60, 1.87], [-1.01, 1.01], 2.66, 2.69)
    box("roof terrace", [1.16, 2.65], [-0.89, 0.89], 0, 0.05)
    box("frame", [1.14, 1.23], [-0.56, 0.56], 0.05, 2.22)
    box("painted iron", [1.23, 1.26], [-0.5, 0.5], 0.06, 2.16)
    box("frame", [1.26, 1.34], [0.36, 0.40], 1.04, 1.09)
    box("frame", [1.34, 1.37], [0.24, 0.40], 1.04, 1.09)
    for lo, hi in ((-1.02, -0.95), (0.95, 1.02)):
        box("frame", [-2.13, -0.37], [lo, hi], 1.72, 2.29)
        for z in np.arange(1.78, 2.28, 0.10):
            box("street trim", [-2.08, -0.42], [lo - 0.035, hi + 0.035], z, z + 0.045)


def service_rows(deck, origin, axes, sites, width, depth, aisle, *, access=None):
    """Reach both outside edges of paired panels from the roof access."""
    # Use the same reduction for both copies of each closing vertex.
    local = shapely.transform(deck, lambda p: np.einsum("ij,kj->ik", p - origin, axes))
    centres = (sites - origin) @ axes.T
    tables = shapely.box(
        centres[:, 0] - width / 2,
        centres[:, 1] - depth,
        centres[:, 0] + width / 2,
        centres[:, 1] + depth,
    )
    if access is None:
        obstacles = shapely.box(-2.56, -1.055, 1.37, 1.055)
        landing = shapely.Point(1.92, 0)
    else:
        obstacles, landing = access
    free = local.difference(obstacles.union(shapely.union_all(tables)))
    # A 60 cm walking envelope plus clearance for rounded buffer corners.
    paths = free.buffer(-0.31, quad_segs=4)
    area = next(
        (part for part in shapely.get_parts(paths) if part.contains(landing)), None
    )
    if area is None:
        return np.zeros(len(sites), dtype=bool), np.empty((0, 2))
    rows = centres[:, None, :] + [[0, -depth - aisle / 2], [0, depth + aisle / 2]]
    shapely.prepare(area)
    served = shapely.contains_xy(area, rows[:, :, 0], rows[:, :, 1]).all(axis=1)
    pads = np.unique(np.round(rows[served].reshape(-1, 2), 6), axis=0)
    # Adjacent rows share pads. Omit pads overhanging a notch or light well.
    spans = shapely.box(
        pads[:, 0] - width / 2 + 0.02,
        pads[:, 1] - 0.28,
        pads[:, 0] + width / 2 - 0.02,
        pads[:, 1] + 0.28,
    )
    return served, pads[shapely.covers(free, spans)]


def draw_walk_pads(meshes, origin, axes, deck, pads, width):
    if not len(pads):
        return
    span = width / 2 - 0.02
    points, faces = members([[-span, span]], [[-0.28, 0.28]], 0, 0.035)
    offsets = np.arange(len(pads))[:, None, None] * len(points)
    vertices = np.broadcast_to(points, (len(pads), *points.shape)).copy()
    vertices[:, :, :2] = (vertices[:, :, :2] + pads[:, None, :]) @ axes + origin
    vertices[:, :, 2] += deck
    meshes.add("roof coping", vertices.reshape(-1, 3), (faces + offsets).reshape(-1, 3))
