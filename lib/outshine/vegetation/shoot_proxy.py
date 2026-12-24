"""Small projected shoots retain the area and tilt of the source blades."""

import numpy as np


def folded_blades(points, faces, *, root, tip, length, shoulder, bend):
    """Replace each eight-sided leaf fan with two triangles about the midrib."""
    blades = points.reshape(-1, 9, 3)
    triangles = points[faces].reshape(-1, 8, 3, 3)
    area = np.cross(triangles[:, :, 1] - triangles[:, :, 0], triangles[:, :, 2] - triangles[:, :, 0])
    mass = np.linalg.norm(area, axis=2)
    centre = np.einsum("ijk,ij->ik", triangles.mean(axis=2), mass) / mass.sum(axis=1)[:, None]
    normal = area.sum(axis=1)
    unit = normal / np.linalg.norm(normal, axis=1)[:, None]
    axis = blades[:, tip] - blades[:, root]
    axis = length * (axis - np.sum(axis * unit, axis=1)[:, None] * unit)
    # The diagonals span a kite. Their cross product equals twice the
    # oriented blade area, so both faces together keep its projected area.
    width = np.cross(normal, axis) / np.sum(axis * axis, axis=1)[:, None]
    height = np.ptp(np.einsum("ijk,ik->ij", blades, unit), axis=1)
    fold = unit * (bend * height)[:, None]
    base = centre - axis * ((1. + shoulder) / 3.) + fold / 3.
    middle = base + shoulder * axis - fold
    vertices = np.stack((base, middle - .5 * width, base + axis, middle + .5 * width), axis=1)
    indices = np.arange(4 * len(blades), dtype="i4").reshape(-1, 4)[:, [[0, 1, 2], [0, 2, 3]]]
    return vertices.reshape(-1, 3), indices.reshape(-1, 3)


def crossed_stems(points, sides):
    """Span every radial extreme of a straight triangular or square stem."""
    rings = points.reshape(-1, 3 * sides + 2, 3)
    ends = np.concatenate((rings[:, :sides], rings[:, 2 * sides:3 * sides]), axis=1)
    a, b = np.array({3: [(0, 1), (1, 2)], 4: [(0, 2), (1, 3)]}[sides]).T
    walls = np.column_stack((a, b, sides + b, sides + a))
    unit = walls[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3)
    indices = unit + (2 * sides * np.arange(len(ends)))[:, None, None]
    return ends.reshape(-1, 3), indices.reshape(-1, 3).astype("i4")
