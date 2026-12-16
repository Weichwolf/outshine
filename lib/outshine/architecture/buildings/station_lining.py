"""Fit replaceable wall panels along the two sides of a station passage."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M as TOL
from outshine.geometry.triangle_projection import project_triangles

from .platform_underpass import HEADROOM_M, WALK_WIDTH_M

WALL = "station wall panel"


def inlay(meshes, name, cells, source, origin, basis, reverse):
    points, faces = project_triangles(cells, source)
    if len(faces):
        meshes.add(name, origin + points @ basis, faces[:, ::-1] if reverse else faces)


def _bays(start, stop):
    # Share the joint rhythm across openings and both sides of the passage.
    edges = np.linspace(start, stop, max(1, round((stop - start) / 1.25)) + 1)
    joint = "#788883"
    for i, (a, b) in enumerate(pairwise(edges)):
        left = a + 0.005 if i else a - TOL
        right = b - 0.005 if i < len(edges) - 2 else b + TOL
        if i:
            yield joint, shapely.box(a - 0.005, -TOL, left, HEADROOM_M + TOL)
        upper = ("#dce2d8", "#e0e4da", "#dae1da", "#dee3da")[i % 4]
        bottom = -TOL
        for top, tint in (
            (0.12, "#435553"),
            (0.82, "#658e84"),
            (0.85, "#dab571"),
            (HEADROOM_M + TOL, upper),
        ):
            yield tint, shapely.box(left, bottom, right, top)
            bottom = top


def _runs(architecture):
    for gallery in architecture.station_concourses:
        yield gallery, np.asarray(gallery.axis.coords)[[0, -1]]
    passage = architecture.platform_underpass
    if passage:
        yield passage, np.asarray(passage.axis.coords)[1:3]


def line_passages(meshes, available, vertices, faces, architecture):
    """Consume only inward-facing main walls left free by stair signs."""
    for room, (start, end) in _runs(architecture):
        along = (end - start) / np.linalg.norm(end - start)
        basis = np.array([[*along, 0], [0, 0, 1], [along[1], -along[0], 0]])
        origin = np.array([*start, room.floor])
        local = (vertices - origin) @ basis.T
        bounds = (shapely.get_coordinates(room.footprint) - start) @ along
        lo, hi = bounds.min(), bounds.max()
        u, z, d = local.T
        inside = (
            (u >= lo - TOL) & (u <= hi + TOL) & (z >= -TOL) & (z <= HEADROOM_M + TOL)
        )
        for side in (-1, 1):
            on_wall = inside & (abs(d - side * WALK_WIDTH_M / 2) <= TOL)
            ids = np.flatnonzero(available & on_wall[faces].all(axis=1))
            if not len(ids):
                continue
            source = local[faces[ids]]
            panels = shapely.polygons(source[:, :, :2])
            reverse = side > 0
            facing = shapely.is_ccw(shapely.get_exterior_ring(panels)) != reverse
            facing &= shapely.area(panels) > 0
            available[ids[facing]] = False
            source, panels = source[facing], panels[facing]
            tints, boxes = map(np.asarray, zip(*_bays(lo, hi), strict=True))
            i, j = shapely.STRtree(boxes).query(panels, "intersects")
            cells = shapely.intersection(panels[i], boxes[j])
            for tint in np.unique(tints[j]):
                hit = tints[j] == tint
                inlay(
                    meshes,
                    f"{WALL} {tint}",
                    cells[hit],
                    source[i[hit]],
                    origin,
                    basis,
                    reverse,
                )
