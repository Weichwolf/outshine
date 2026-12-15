"""Low-profile paired photovoltaic tables within a ballasted roof field."""

import numpy as np
import shapely

from ._rectangle import minimum_rectangle
from .facade import members

MODULE_M = 1.78
HALF_DEPTH_M = 1.08
GAP_M = 0.04
HALF_RUN_M = (3 * MODULE_M + 2 * GAP_M) / 2


def _stations(lo, hi, span, aisle):
    count = int((hi - lo + aisle) // (span + aisle))
    return (lo + hi) / 2 + (np.arange(count) - (count - 1) / 2) * (span + aisle)


def table_sites(bed):
    """Align with the roof, keeping whole tables clear of courts and notches."""
    rect = shapely.get_coordinates(minimum_rectangle(bed))
    edges = np.diff(rect, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    index = lengths.argmax()
    x, y = edges[index] / lengths[index]
    axes = np.array([[x, y], [-y, x]])
    points = shapely.get_coordinates(bed) @ axes.T
    (west, south), (east, north) = points.min(axis=0), points.max(axis=0)
    along = _stations(west, east, 2 * HALF_RUN_M, 0.9)
    across = _stations(south, north, 2 * HALF_DEPTH_M + GAP_M, 0.75)
    centres = np.stack(np.meshgrid(along, across), axis=-1).reshape(-1, 2) @ axes
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * [
        HALF_RUN_M,
        HALF_DEPTH_M + GAP_M / 2,
    ]
    tables = shapely.polygons(centres[:, None, :] + corners @ axes)
    return centres[shapely.covers(bed, tables)], axes


def draw_solar_tables(meshes, bed, deck):
    centres, axes = table_sites(bed)
    if not len(centres):
        return

    def repeat(material, points, faces):
        points[:, :2] = points[:, :2] @ axes
        origins = np.column_stack((centres, np.full(len(centres), deck)))
        offsets = np.arange(len(centres))[:, None, None] * len(points)
        meshes.add(
            material,
            (origins[:, None, :] + points).reshape(-1, 3),
            (faces + offsets).reshape(-1, 3),
        )

    starts = np.arange(3) * (MODULE_M + GAP_M) - HALF_RUN_M
    modules = starts[:, None] + [0, MODULE_M]
    feet = (starts[:, None] + [0.28, MODULE_M - 0.28]).ravel()[:, None] + [-0.04, 0.04]
    for side in (-1, 1):

        def tilted(spans, levels, bottom, top, side=side):
            vertices, faces = members(spans, [levels], bottom, top)
            vertices[:, 2] += vertices[:, 1] * 0.15
            vertices[:, :2] *= side
            vertices[:, 1] -= side * (HALF_DEPTH_M + GAP_M / 2)
            return vertices, faces

        base, faces = tilted(feet, [0.065, HALF_DEPTH_M - 0.065], 0, 0.04)
        base.reshape(-1, 8, 3)[:, :4, 2] = 0
        repeat("frame", base, faces)
        repeat("frame", *tilted(modules, [0, HALF_DEPTH_M], 0.04, 0.075))
        repeat(
            "solar glass",
            *tilted(
                modules + [0.025, -0.025], [0.025, HALF_DEPTH_M - 0.025], 0.075, 0.081
            ),
        )
