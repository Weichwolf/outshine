"""Construct wall panels, frame members and planar openings in local axes."""

import numpy as np
import shapely


def rectangles(horizontal, vertical):
    intervals = np.concatenate(
        (
            np.repeat(horizontal, len(vertical), axis=0),
            np.tile(vertical, (len(horizontal), 1)),
        ),
        axis=1,
    )
    return intervals[:, [[0, 2], [1, 2], [1, 3], [0, 3]]]


def face_grid(count):
    return (np.arange(count)[:, None, None] * 4 + [[0, 1, 2], [0, 2, 3]]).reshape(-1, 3)


def members(u, v, setback, projection):
    corners = rectangles(u, v)
    planes = (
        np.broadcast_to([setback, projection], (len(corners), 4, 2))
        .transpose(0, 2, 1)
        .reshape(-1, 8, 1)
    )
    points = np.concatenate((np.tile(corners, (1, 2, 1)), planes), axis=2)
    quads = [
        [3, 2, 1, 0],
        [4, 5, 6, 7],
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [3, 0, 4, 7],
    ]
    signs = np.asarray(quads)[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    faces = np.arange(len(points))[:, None, None] * 8 + signs
    return points.reshape(-1, 3), faces.reshape(-1, 3)


def pane_dividers(width):
    panes = max(2, round(width / 0.9))
    return width * np.arange(1, panes) / panes


def wall_panel(meshes, a, b, bottom, top, material):
    meshes.add(
        material,
        np.column_stack(([a, b, b, a], [bottom, bottom, top, top])),
        ((0, 1, 2), (0, 2, 3)),
    )


def placed(meshes, material, vertices, faces, a, axis, normal, bottom):
    u, v, n = vertices.T
    xy = a + u[:, None] * axis + n[:, None] * normal
    meshes.add(material, np.column_stack((xy, bottom + v)), faces)


def clipped_wall(visible, holes):
    area = visible.difference(shapely.union_all(holes)) if holes else visible
    triangles = shapely.orient_polygons(
        shapely.get_parts(shapely.constrained_delaunay_triangles(area))
    )
    points = shapely.get_coordinates(triangles).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
    return np.column_stack((points, np.zeros(len(points)))), np.arange(
        len(points)
    ).reshape(-1, 3)
