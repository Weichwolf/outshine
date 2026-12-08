"""Build a closed material boundary from a common horizontal prism arrangement."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.triangulation import TRIANGLE_EDGES, triangle_edge_index

XY_PRECISIONS_M = (1e-12, 1e-13, 1e-11)
VOLUME_TOLERANCE_M3 = 1e-9


def _arrangement(footprints, precision):
    footprints = shapely.set_precision(footprints, precision)
    boundaries = shapely.union_all(shapely.boundary(footprints), grid_size=precision)
    cells = shapely.get_parts(shapely.polygonize(shapely.get_parts(boundaries)))
    triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(cells))
    corners = shapely.get_coordinates(shapely.orient_polygons(triangles))
    corners = corners.reshape(-1, 4, 2)[:, :3]
    xy, indices = np.unique(corners.reshape(-1, 2), axis=0, return_inverse=True)
    triangles = indices.reshape(-1, 3)
    contains = shapely.covers(footprints[:, None], shapely.points(corners.mean(axis=1)))
    edges, occurrences, counts = triangle_edge_index(xy, triangles)
    if (counts > 2).any():
        raise ValueError("Prism arrangement has overlapping triangle edges")
    directed = triangles[:, TRIANGLE_EDGES].reshape(-1, 2)
    side = (directed[:, 0] > directed[:, 1]).astype(np.intp)
    neighbours = np.full((len(edges), 2), -1)
    neighbours[occurrences.ravel(), side] = np.repeat(np.arange(len(triangles)), 3)
    return xy, triangles, edges, neighbours, contains


def _boundary(footprints, levels, active, materials, precision, max_triangles):
    xy, triangles, edges, neighbours, contains = _arrangement(footprints, precision)
    source = np.arange(len(footprints))[:, None, None]
    owners = np.where(active[:, :, None] & contains[:, None, :], source, -1).max(axis=0)
    layers = np.pad(owners, ((1, 1), (0, 0)), constant_values=-1)
    size = len(xy)
    faces, roles = [], []
    for level, (below, above) in enumerate(pairwise(layers)):
        top = (below >= 0) & (above < 0)
        bottom = (above >= 0) & (below < 0)
        faces.extend(
            (triangles[top] + level * size, triangles[bottom, ::-1] + level * size)
        )
        roles.extend((materials[below[top]], materials[above[bottom]]))
    for level, layer in enumerate(owners):
        sides = np.where(neighbours >= 0, layer[neighbours], -1)
        boundary = (sides[:, 0] >= 0) != (sides[:, 1] >= 0)
        lower = edges[boundary] + level * size
        right = sides[boundary, 1] >= 0
        lower[right] = lower[right, ::-1]
        quad = np.column_stack((lower, lower[:, ::-1] + size))
        faces.append(quad[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3))
        roles.append(np.repeat(materials[sides[boundary].max(axis=1)], 2))
    if sum(len(batch) for batch in faces) > max_triangles:
        return None
    faces = np.concatenate(faces)
    used, indices = np.unique(faces, return_inverse=True)
    level, point = np.divmod(used, size)
    vertices = np.column_stack((xy[point], levels[level]))
    return vertices, indices.reshape(-1, 3).astype(np.uint32), np.concatenate(roles)


def prism_boundary(sources, max_triangles):
    import manifold3d as manifold

    footprints = np.array([source.polygon for source in sources])
    levels = np.array(
        sorted({z for source in sources for z in (source.low_m, source.high_m)})
    )
    active = np.array(
        [
            (levels[:-1] >= source.low_m) & (levels[1:] <= source.high_m)
            for source in sources
        ]
    )
    expected = sum(
        shapely.union_all(footprints[mask]).area * height
        for mask, height in zip(active.T, np.diff(levels), strict=True)
    )
    materials = np.array([source.material for source in sources], dtype=np.uint16)
    exceeded = False
    for precision in XY_PRECISIONS_M:
        product = _boundary(
            footprints, levels, active, materials, precision, max_triangles
        )
        if product is None:
            exceeded = True
            continue
        vertices, faces, roles = product
        corner, end, tip = vertices[faces].transpose(1, 0, 2)
        volume = np.einsum("ij,ij->", corner, np.cross(end - corner, tip - corner)) / 6
        if abs(volume - expected) > VOLUME_TOLERANCE_M3:
            continue
        replay = manifold.Manifold(manifold.Mesh64(vertices, faces.astype(np.uint64)))
        if (
            replay.status() == manifold.Error.NoError
            and abs(replay.volume() - expected) <= VOLUME_TOLERANCE_M3
        ):
            return {"vertices": vertices, "faces": faces, "roles": roles}
    if exceeded:
        raise ValueError("Prism boundary exceeds triangle capacity")
    raise ValueError("Prism boundary loses topology or volume on mesh roundtrip")
