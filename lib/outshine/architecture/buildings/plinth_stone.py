"""Bonded splash courses at exposed residential floor edges."""

import numpy as np

from .entrances import edge_frame
from .facade import RELIEF_PIXELS, members, placed
from .hillside import HEAD_DEPTH_M

JOINT_M = 0.012
FACING_M = 0.048
CAP_M = 0.065
TOP_M = 0.32
COURSE_M = 0.33


def draw_plinth(meshes, a, b, floor, sole, view, site, basement_glazing):
    if np.linalg.norm(b - a) < 1.2:
        return
    width, axis, normal = edge_frame(a, b)
    eye = np.asarray(view.eye) - a
    foot = np.clip(eye @ axis, 0, width)
    distance = np.hypot(np.linalg.norm(eye - foot * axis), view.elevation - floor)
    if distance * RELIEF_PIXELS > CAP_M * view.focal:
        return
    ends = np.array([a + axis * CAP_M, b - axis * CAP_M])
    if not site.clear_projection(ends, normal, CAP_M):
        return
    count = max(1, round(width / 1.05))
    pitch = width / count
    base = max(sole - floor, -HEAD_DEPTH_M if basement_glazing else -1.0)
    for row in range(int(np.ceil((TOP_M - base) / COURSE_M))):
        high = TOP_M - row * COURSE_M
        low = max(base, high - COURSE_M + JOINT_M)
        if high - low < JOINT_M:
            break
        cuts = np.linspace(0, width, count + 1)
        if row % 2:
            cuts = np.r_[0, cuts[:-1] + pitch / 2, width]
        spans = np.column_stack((cuts[:-1], cuts[1:])) + [JOINT_M / 2, -JOINT_M / 2]
        spans[0, 0], spans[-1, 1] = CAP_M, width - CAP_M
        block = members(spans, [[low, high]], -0.004, FACING_M)
        placed(meshes, "plinth stone", *block, a, axis, normal, floor)
    coping = members([[CAP_M, width - CAP_M]], [[TOP_M, TOP_M + 0.04]], -0.004, CAP_M)
    placed(meshes, "street trim", *coping, a, axis, normal, floor)
