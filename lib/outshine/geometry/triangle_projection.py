"""Interpolate clipped polygons on their source triangles."""

import numpy as np
import shapely


def height_on_triangles(xy, xyz):
    """Evaluate each nonvertical triangle at its own batch of planar points."""
    a = xyz[:, 0]
    n = np.cross(xyz[:, 1] - a, xyz[:, 2] - a)
    dz = -np.einsum("ijk,ik->ij", xy - a[:, None, :2], n[:, :2]) / n[:, 2, None]
    return a[:, 2, None] + dz


def project_triangles(cells, ground, *, corner_tolerance=0.0):
    """Lift each clipped cell to its own source triangle in a local XY frame.

    Constrained triangulation visits polygon members of mixed collections,
    ignoring point and line contacts. Each output corner inherits height
    and any additional affine fields from the same parent. Faces wind
    counterclockwise in XY, independently of the source winding.
    """
    triangles, owner = shapely.get_parts(
        shapely.constrained_delaunay_triangles(cells), return_index=True
    )
    xy = shapely.get_coordinates(shapely.orient_polygons(triangles)).reshape(-1, 4, 2)[
        :, :3
    ]
    xyz = ground[owner]
    heights = [height_on_triangles(xy, xyz[..., :3])]
    heights.extend(
        height_on_triangles(xy, xyz[..., [0, 1, field]])
        for field in range(3, xyz.shape[2])
    )
    vertices = np.dstack((xy, *heights))
    if corner_tolerance:
        # GEOS rounds cut cells. Keep parent corners identical to the uncut
        # triangles that still use the original coordinates and heights.
        close = (abs(xy[:, :, None, :] - xyz[:, None, :, :2]) <= corner_tolerance).all(
            axis=-1
        )
        triangle, corner = np.nonzero(close.sum(axis=2) == 1)
        vertices[triangle, corner] = xyz[
            triangle, close[triangle, corner].argmax(axis=1)
        ]
    vertices = vertices.reshape(-1, xyz.shape[2])
    return vertices, np.arange(len(vertices)).reshape(-1, 3)
