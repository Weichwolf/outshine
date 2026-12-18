"""Solved ground and path clearances shared by detached rock fields."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import MESH_FOOTPRINT_GRID_M, mesh_footprint
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    indexed_surface_elevations,
)
from outshine.vegetation.open_cover import planting_surface


@dataclass(frozen=True)
class RockField:
    mesh: tuple
    footprints: object
    blocks: tuple = ()
    blend: np.ndarray | None = None
    face_offsets: tuple[int, ...] = ()


def _site_windows(sites, margin):
    """Index occupied cells so a triangle spanning several sites is kept once."""
    # A full cell on each side covers every probe, footprint and route buffer.
    pitch = max(4.0, margin, np.ptp(sites, axis=0).max() / 256)
    cells = np.floor(sites / pitch).astype(int)
    origin = cells.min(axis=0)
    cells -= origin
    shape = cells.max(axis=0) + 2
    counts = np.zeros(shape, dtype=int)
    counts[tuple((cells + 1).T)] = 1
    prefix = counts.cumsum(axis=0).cumsum(axis=1)

    def nearby(mesh):
        if mesh is None:
            return None
        vertices, faces = mesh
        xy = vertices[faces, :2]
        a, b, c = xy.transpose(1, 0, 2)
        low = np.minimum(np.minimum(a, b), c)
        high = np.maximum(np.maximum(a, b), c)
        left, bottom = np.clip(np.floor(low / pitch).astype(int) - origin - 1, 0, shape - 1).T
        right, top = np.clip(np.floor(high / pitch).astype(int) - origin + 2, 0, shape - 1).T
        occupied = prefix[right, top] - prefix[right, bottom] - prefix[left, top] + prefix[left, bottom]
        selected = faces[occupied > 0]
        return (vertices, selected) if len(selected) else None

    return nearby


def rock_support(
    surfaces, centre, reach, exclusion, *, materials=SOIL_MATERIALS, route_margin_m=0.28,
    sites=None, site_radius_m=0.0,
):
    if sites is not None and not len(sites):
        return None
    nearby = None if sites is None else _site_windows(sites, site_radius_m + route_margin_m)
    ground = planting_surface(surfaces, centre, materials, reach=reach)
    if nearby is not None:
        ground = nearby(ground)
    if ground is None:
        return None
    # Allow for rounding on both sides of a projected triangle seam.
    clearance = mesh_footprint(ground).buffer(2 * MESH_FOOTPRINT_GRID_M, quad_segs=2)
    routes = planting_surface(surfaces, centre, ROUTE_MATERIALS, reach=reach)
    if nearby is not None:
        routes = nearby(routes)
    if routes is not None:
        reserved = mesh_footprint(routes)
        if route_margin_m:
            reserved = reserved.buffer(route_margin_m)
        clearance = clearance.difference(reserved)
    if isinstance(exclusion, tuple):
        # A candidate field only needs reservations touching its solved support.
        index = shapely.STRtree(exclusion)
        nearby = np.sort(index.query(clearance))
        exclusion = shapely.union_all(index.geometries[nearby]) if len(nearby) else None
    if exclusion is not None:
        clearance = clearance.difference(exclusion)
    if clearance.is_empty:
        return None
    return indexed_surface_elevations(ground), clearance


def block_footprints(meshes):
    return shapely.union_all(
        [shapely.MultiPoint(vertices[:, :2]).convex_hull for vertices, _ in meshes]
    )


def rock_field_mesh(meshes, footprints):
    vertices, faces = zip(*meshes, strict=True)
    starts = np.r_[0, np.cumsum(list(map(len, vertices)))[:-1]]
    joined = (
        np.concatenate(vertices),
        np.concatenate(
            [part + first for part, first in zip(faces, starts, strict=True)]
        ),
    )
    offsets = tuple(map(int, np.r_[0, np.cumsum(list(map(len, faces)))]))
    return RockField(joined, footprints, face_offsets=offsets)
