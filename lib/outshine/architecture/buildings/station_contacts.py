"""Verify both sides of stair contacts against emitted station triangles."""

import numpy as np
import shapely

from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.contracts import Mesh
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M


def _seated(surface, port, direction):
    """Check full edge coverage and every linear height interval on one side."""
    if surface is None:
        return False
    vertices, faces = surface
    edge = shapely.LineString(port.edge)
    tol = CONTACT_TOLERANCE_M
    window = scan_window_faces(vertices, faces, edge.buffer(tol).bounds)
    cells = vertices[faces[window]]
    # The same material may occur on other storeys and on both sides of
    # this edge. A tread cannot serve as evidence for its own landing.
    side = (cells[:, :, :2].mean(axis=1) - port.point) @ direction
    levels = cells[:, :, 2]
    owned = cells[
        (side > 0)
        & (levels.min(axis=1) <= port.elevation + tol)
        & (levels.max(axis=1) >= port.elevation - tol)
    ]
    if not len(owned):
        return False
    mesh = Mesh(owned.reshape(-1, 3), np.arange(owned.size // 3).reshape(-1, 3))
    profile = pavement_edge_profile(mesh, surface_index(mesh), edge)
    return profile is not None and bool(
        np.all(abs(np.asarray(profile.coords)[:, 2] - port.elevation) <= tol)
    )


def _treads_covered(surface, stair):
    """Require the full plan area of every tread at its own elevation."""
    vertices, faces = surface
    ids = scan_window_faces(vertices, faces, stair.footprint.bounds)
    cells = vertices[faces[ids]]
    tol = CONTACT_TOLERANCE_M
    for tread, z in zip(stair.treads, stair.heights, strict=True):
        flat = cells[np.all(abs(cells[:, :, 2] - z) <= tol, axis=1)]
        if not len(flat):
            return False
        panels = shapely.polygons(flat[:, :, :2])
        cover = shapely.union_all(panels[shapely.area(panels) > tol**2])
        if not cover.buffer(tol).covers(tread):
            return False
    return True


def verified_stair_contacts(meshes, concourse):
    for branch in concourse.branches:
        stair = branch.stair
        low, high = stair.ports
        along = np.subtract(high.point, low.point)
        treads = meshes.get(stair.material)
        if not (
            _seated(meshes.get("station terrazzo"), low, -along)
            and _seated(treads, low, along)
            and _treads_covered(treads, stair)
            and _seated(treads, high, -along)
            and _seated(meshes.get("paving"), high, along)
        ):
            return False
    return bool(concourse.branches)
