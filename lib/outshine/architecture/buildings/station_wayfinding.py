"""Fit flush enamel stair signs to the wall faces of built station passages."""

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.materials.palette import STATION_SIGN_DIFFUSER
from outshine.terrain.ground_surface import project_triangles

WALL = "station wall panel"


def _approaches(architecture):
    for gallery in architecture.station_concourses:
        for branch in gallery.branches:
            yield branch.stair, branch.approach.length
    passage = architecture.platform_underpass
    if passage:
        path = np.asarray(passage.axis.coords)
        for stair, a, b in zip(
            passage.stairs, path[[0, -1]], path[[1, -2]], strict=True
        ):
            yield stair, np.linalg.norm(b - a)


def _mark(cover, run):
    """Local x increases towards the stair. Never extend a symbol across a gap."""
    stripe = shapely.box(-0.30, 0.12, -0.04, 2.32)
    if not cover.covers(stripe):
        return None
    chevron = shapely.Polygon(
        [
            (-0.25, 1.37),
            (-0.18, 1.37),
            (-0.08, 1.53),
            (-0.18, 1.69),
            (-0.25, 1.69),
            (-0.15, 1.53),
        ]
    )
    board = shapely.box(-run - 0.68, 1.16, -run + 0.68, 1.90)
    if not cover.covers(board):
        return stripe, chevron
    arrow = shapely.Polygon(
        [
            (0.06, 1.48),
            (0.38, 1.48),
            (0.38, 1.33),
            (0.60, 1.53),
            (0.38, 1.73),
            (0.38, 1.58),
            (0.06, 1.58),
        ]
    )
    steps = shapely.LineString(
        [
            (-0.58, 1.33),
            (-0.43, 1.33),
            (-0.43, 1.47),
            (-0.28, 1.47),
            (-0.28, 1.61),
            (-0.13, 1.61),
            (-0.13, 1.75),
        ]
    ).buffer(0.046, cap_style="flat", join_style="mitre")
    icon = shapely.transform(steps.union(arrow), lambda xy: xy - [run, 0])
    return stripe.union(board), chevron.union(icon)


def _inlay(meshes, name, cells, source, origin, basis, reverse):
    parts, parent = shapely.get_parts(cells, return_index=True)
    keep = shapely.area(parts) > 0
    if not keep.any():
        return
    points, faces = project_triangles(parts[keep], source[parent[keep]])
    meshes.add(name, origin + points @ basis, faces[:, ::-1] if reverse else faces)


def signed_station_walls(vertices, faces, architecture):
    """Partition visible panels only. Keep the support and clearance mesh intact."""
    if not architecture.station_concourses and not architecture.platform_underpass:
        yield WALL, vertices, faces
        return
    available = np.ones(len(faces), dtype=bool)
    output = MeshBuffers()
    for stair, run in _approaches(architecture):
        low, high = stair.ports
        along = np.subtract(high.point, low.point)
        along /= np.linalg.norm(along)
        basis = np.array([[*along, 0], [0, 0, 1], [along[1], -along[0], 0]])
        for corner in low.edge:
            origin = np.array([*corner, low.elevation])
            local = (vertices - origin) @ basis.T
            coplanar = np.abs(local[:, 2]) <= CONTACT_TOLERANCE_M
            ids = np.flatnonzero(available & coplanar[faces].all(axis=1))
            if not len(ids):
                continue
            source = local[faces[ids]]
            panels = shapely.polygons(source[:, :, :2])
            # The same plane can also carry the back of a neighbouring room.
            reverse = np.dot(low.point - corner, basis[2, :2]) < 0
            facing = shapely.is_ccw(shapely.get_exterior_ring(panels)) != reverse
            facing &= shapely.area(panels) > 0
            ids, source, panels = ids[facing], source[facing], panels[facing]
            mark = _mark(shapely.union_all(panels), run)
            if mark is None:
                continue
            field, symbol = mark
            hit = shapely.area(shapely.intersection(panels, field)) > 0
            panels, source = panels[hit], source[hit]
            available[ids[hit]] = False
            for name, cells in (
                (WALL, shapely.difference(panels, field)),
                (
                    "green enamel",
                    shapely.intersection(panels, field.difference(symbol)),
                ),
                (STATION_SIGN_DIFFUSER, shapely.intersection(panels, symbol)),
            ):
                _inlay(output, name, cells, source, origin, basis, reverse)
    if available.any():
        yield WALL, vertices, faces[available]
    output.pack()
    for name, (points, triangles) in output.items():
        yield name, points, triangles
