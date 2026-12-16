"""Bonded splash courses at exposed residential floor edges."""

import numpy as np
import shapely

from .entrances import APPROACH_WIDTH_M, edge_frame
from .facade import RELIEF_PIXELS, members, placed
from .hillside import HEAD_DEPTH_M

JOINT_M = 0.012
FACING_M = 0.048
CAP_M = 0.065
TOP_M = 0.32
COURSE_M = 0.33


def _frontage_runs(a, b, axis, normal, width, entry):
    if entry is None:
        yield CAP_M, width - CAP_M
        return
    left = entry.station - APPROACH_WIDTH_M / 2
    right = entry.station + APPROACH_WIDTH_M / 2
    # Only the part against the wall matters, even when the path turns back.
    strip = shapely.Polygon([a, b, b + normal * CAP_M, a + normal * CAP_M])
    for area in (entry.approach, entry.stairs):
        if area is None:
            continue
        points = shapely.get_coordinates(strip.intersection(area))
        if len(points):
            stations = (points - a) @ axis
            left = min(left, stations.min())
            right = max(right, stations.max())
    yield CAP_M, left - JOINT_M
    yield right + JOINT_M, width - CAP_M


def draw_plinth(meshes, a, b, floor, sole, view, site, basement_glazing, entry):
    if np.linalg.norm(b - a) < 1.2:
        return
    width, axis, normal = edge_frame(a, b)
    eye = np.asarray(view.eye) - a
    foot = np.clip(eye @ axis, 0, width)
    distance = np.hypot(np.linalg.norm(eye - foot * axis), view.elevation - floor)
    if distance * RELIEF_PIXELS > CAP_M * view.focal:
        return
    base = max(sole - floor, -HEAD_DEPTH_M if basement_glazing else -1.0)
    for start, end in _frontage_runs(a, b, axis, normal, width, entry):
        if end - start < COURSE_M:
            continue
        ends = a + np.outer([start, end], axis)
        if site.clear_projection(ends, normal, CAP_M):
            _stone_run(meshes, ends[0], axis, normal, end - start, floor, base)


def _stone_run(meshes, origin, axis, normal, width, floor, base):
    count = max(1, round(width / 1.05))
    pitch = width / count
    for row in range(int(np.ceil((TOP_M - base) / COURSE_M))):
        high = TOP_M - row * COURSE_M
        low = max(base, high - COURSE_M + JOINT_M)
        if high - low < JOINT_M:
            break
        cuts = np.linspace(0, width, count + 1)
        if row % 2:
            cuts = np.r_[0, cuts[:-1] + pitch / 2, width]
        spans = np.column_stack((cuts[:-1], cuts[1:])) + [JOINT_M / 2, -JOINT_M / 2]
        spans[0, 0], spans[-1, 1] = 0, width
        block = members(spans, [[low, high]], -0.004, FACING_M)
        placed(meshes, "plinth stone", *block, origin, axis, normal, floor)
    coping = members([[0, width]], [[TOP_M, TOP_M + 0.04]], -0.004, CAP_M)
    placed(meshes, "street trim", *coping, origin, axis, normal, floor)
