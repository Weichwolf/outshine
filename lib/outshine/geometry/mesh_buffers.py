"""Accumulate indexed surface geometry by material."""

from typing import NamedTuple

import numpy as np
import shapely


class SurfaceDraw(NamedTuple):
    material: str
    vertices: np.ndarray
    faces: np.ndarray
    blend: np.ndarray | None = None
    pavement: tuple[float, float] | None = None
    normals: np.ndarray | None = None


class MeshBuffers(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.surface_blends = {}

    def add(self, name, vertices, faces):
        points, triangles = self.setdefault(name, ([], []))
        vertices = np.asarray(vertices)
        faces = np.asarray(faces) + len(points)
        if isinstance(points, np.ndarray):
            self[name] = (
                _append_rows(points, vertices),
                _append_rows(np.asarray(triangles), faces),
            )
            return
        triangles.extend(faces.tolist())
        points.extend(vertices.tolist())

    def pack(self):
        for name, (vertices, faces) in self.items():
            self[name] = np.asarray(vertices), np.asarray(faces)


def _append_rows(rows, added):
    if not len(added):
        return rows
    if not len(rows):
        return added.copy()
    return np.concatenate((rows, added))


def add_polygon_cap(meshes, name, polygon, elevation, *, underside=False):
    triangles = shapely.orient_polygons(
        shapely.get_parts(shapely.constrained_delaunay_triangles(polygon))
    )
    if not len(triangles):
        return
    xy = np.array([t.exterior.coords[:3] for t in triangles]).reshape(-1, 2)
    z = np.broadcast_to(elevation(xy), len(xy))
    faces = np.arange(len(xy)).reshape(-1, 3)
    meshes.add(name, np.column_stack((xy, z)), faces[:, ::-1] if underside else faces)


def boundary_edge_mask(edges, boundary):
    xy = edges[:, :, :2]
    shapely.prepare(boundary)
    midpoint = shapely.dwithin(boundary, shapely.points(xy.mean(axis=1)), 1e-6)
    endpoints = shapely.dwithin(
        boundary, shapely.points(xy[midpoint].reshape(-1, 2)), 1e-6
    ).reshape(-1, 2)
    midpoint[midpoint] = endpoints.all(axis=1)
    return midpoint


def boundary_edges(edges, boundary):
    return edges[boundary_edge_mask(edges, boundary)]


def vertical_faces(meshes, name, edges, heights):
    if len(edges):
        other = edges.copy()
        other[:, :, 2] = heights
        open_ends = other[:, :, 2] != edges[:, :, 2]
        if not open_ends.any():
            return
        walls = np.concatenate((edges, other), axis=1).reshape(-1, 3)
        faces = np.arange(len(edges))[:, None] * 4 + [0, 2, 1, 1, 2, 3]
        meshes.add(name, walls, faces.reshape(-1, 3)[open_ends.ravel()])


def index_triangles(vertices, triangles):
    """Deduplicate vertices within this triangle batch."""
    vertices = np.asarray(vertices)
    width = vertices.shape[1] if vertices.ndim == 2 else 3
    points = vertices[triangles].reshape(-1, width)
    visible, indices = np.unique(points, axis=0, return_inverse=True)
    return visible, indices.reshape(triangles.shape)


def weld_triangle_corners(corners, tolerance):
    keys = np.rint(corners / tolerance).astype(np.int64)
    _, first, indices = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    return corners[first], indices.reshape(-1, 3)
