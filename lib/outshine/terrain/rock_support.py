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


def rock_support(
    surfaces, centre, reach, exclusion, *, materials=SOIL_MATERIALS, route_margin_m=0.28,
):
    ground = planting_surface(surfaces, centre, materials, reach=reach)
    if ground is None:
        return None
    # Allow for rounding on both sides of a projected triangle seam.
    clearance = mesh_footprint(ground).buffer(2 * MESH_FOOTPRINT_GRID_M, quad_segs=2)
    routes = planting_surface(surfaces, centre, ROUTE_MATERIALS, reach=reach)
    if routes is not None:
        reserved = mesh_footprint(routes)
        if route_margin_m:
            reserved = reserved.buffer(route_margin_m)
        clearance = clearance.difference(reserved)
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
