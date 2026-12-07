"""Interior geometry visible through a fitted street window."""

import numpy as np
import shapely

from ..facade import face_grid, members, placed

WINDOW_RECESS_M = 0.135


def draw_window_room(meshes, opening, a, axis, normal, bottom, height, footprint):
    x0, _, x1, top = opening
    left, right = x0 - 0.25, x1 + 0.25
    near = -WINDOW_RECESS_M
    ceiling = min(height - 0.12, 3.0)
    if footprint is None or ceiling <= top + 0.02:
        return False

    for back in (-3.0, -2.3, -1.65):
        xy = np.array([[left, near], [right, near], [right, back], [left, back]])
        room = shapely.Polygon(a + xy[:, :1] * axis + xy[:, 1:] * normal)
        if footprint.contains_properly(room):
            break
    else:
        return False

    floor = np.column_stack((xy[:, 0], np.full(4, 0.015), xy[:, 1]))
    upper = floor.copy()
    upper[:, 1] = ceiling
    vertices = np.vstack((floor, upper))
    quads = np.array([[0, 3, 7, 4], [3, 2, 6, 7], [2, 1, 5, 6], [7, 6, 5, 4]])
    room_faces = quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    placed(meshes, "interior plaster", vertices, room_faces, a, axis, normal, bottom)
    placed(meshes, "interior floor", floor, face_grid(1), a, axis, normal, bottom)

    cabinet = members(
        [[left + 0.12, right - 0.12]], [[0.015, 0.69]], back + 0.06, back + 0.41
    )
    placed(meshes, "interior joinery", *cabinet, a, axis, normal, bottom)
    return True
