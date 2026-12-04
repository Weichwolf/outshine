"""Replace portions of fitted carriageways with their shared junction surfaces."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    triangle_weights,
)
from outshine.geometry.triangulation import conform_triangles
from outshine.geometry.welding import weld_vertices
from outshine.terrain.ground_surface import cut_terrain

from .bridge_junctions import BridgeJunction
from .heights import HeightBudget
from .surface import _orient_surface

XY_WELD_M = 1e-8
DEFAULT_BUDGET = HeightBudget()


def _faces(mesh):
    return shapely.polygons(mesh.vertices[mesh.triangles, :2])


def _inherited_heights(source, parents, triangles, vertices, faces):
    output, parent = shapely.STRtree(parents).query(
        shapely.centroid(triangles), "within"
    )
    if not np.array_equal(output, np.arange(len(faces))):
        return False
    before = np.repeat(source[parent], 3, axis=0)
    after = vertices[faces].reshape(-1, 3)
    weights = triangle_weights(before[:, :, :2], after[:, :2])
    dz = (weights * before[:, :, 2]).sum(axis=1) - after[:, 2]
    return np.isfinite(dz).all() and abs(dz).max(initial=0) <= CONTACT_TOLERANCE_M


def join_profiled_pavement(profiles, junctions, *, budget=DEFAULT_BUDGET):
    """Emit a same-level pavement with explicit ownership of each junction edit."""
    entries = tuple(junctions)
    meshes = (*profiles.values(), *(patch.mesh for _, patch in entries))
    if not meshes or sum(len(mesh.triangles) for mesh in meshes) > budget.max_faces:
        return None
    projected = [_faces(mesh) for mesh in meshes]
    if not all(shapely.coverage_is_valid(faces) for faces in projected):
        return None
    outlines = [shapely.coverage_union_all(faces) for faces in projected]
    patch_footprints = outlines[len(profiles) :]
    if any(
        found.symmetric_difference(patch.footprint).area
        > found.length * CONTACT_TOLERANCE_M
        for found, (_, patch) in zip(patch_footprints, entries, strict=True)
    ):
        return None
    replacements = [
        (window.approaches, shapely.set_precision(window.footprint, 1e-6))
        for window, _ in entries
    ]
    parts = []
    for index, profile in profiles.items():
        mask = shapely.union_all([area for ids, area in replacements if index in ids])
        vertices, faces = cut_terrain(profile.vertices, profile.triangles, mask)
        parts.append(vertices[faces])
    parts.extend(patch.mesh.vertices[patch.mesh.triangles] for _, patch in entries)
    xyz = np.concatenate(parts).reshape(-1, 3)
    if not len(xyz) or len(xyz) // 3 > budget.max_faces:
        return None
    points, indices = np.unique(xyz[:, :2], axis=0, return_inverse=True)
    if len(points) > budget.max_vertices:
        return None
    try:
        xy, welded, _ = weld_vertices(
            points,
            XY_WELD_M,
            max_vertices=budget.max_vertices,
            max_pairs=budget.max_faces,
        )
        labels = welded[indices]
        low, high = np.full(len(xy), np.inf), np.full(len(xy), -np.inf)
        np.minimum.at(low, labels, xyz[:, 2])
        np.maximum.at(high, labels, xyz[:, 2])
        if (high - low).max() > CONTACT_TOLERANCE_M:
            return None
        faces = labels.reshape(-1, 3)
        parents = shapely.polygons(xy[faces])
        nondegenerate = shapely.area(parents) > XY_WELD_M**2
        faces, _ = conform_triangles(
            xy,
            faces[nondegenerate],
            max_faces=budget.max_faces,
            max_candidates=8 * budget.max_faces,
        )
    except ValueError:
        return None
    triangles = shapely.polygons(xy[faces])
    if not shapely.coverage_is_valid(triangles):
        return None
    vertices = np.c_[xy, low]
    if not _inherited_heights(
        xyz.reshape(-1, 3, 3)[nondegenerate],
        parents[nondegenerate],
        triangles,
        vertices,
        faces,
    ):
        return None
    footprint = shapely.coverage_union_all(triangles)
    expected = shapely.union_all(outlines)
    if (
        footprint.symmetric_difference(expected).area
        > expected.length * CONTACT_TOLERANCE_M
    ):
        return None
    return BridgeJunction(footprint, Mesh(vertices, _orient_surface(vertices, faces)))
