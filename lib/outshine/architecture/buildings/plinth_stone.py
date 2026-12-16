"""Bonded splash courses at exposed floor edges and storefronts."""

import numpy as np
import shapely

from .dining_portal import DISPLAY_SILL_M, PANEL_BASE_M
from .entrances import APPROACH_WIDTH_M, edge_frame
from .facade import RELIEF_PIXELS, SILL_MARGIN_M, members, placed
from .hillside import BASEMENT_BAND_M, HEAD_DEPTH_M

JOINT_M = 0.012
FACING_M = 0.048
CAP_M = 0.065
CAP_HEIGHT_M = 0.04
TOP_M = 0.32
COURSE_M = (TOP_M + HEAD_DEPTH_M) / 2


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


def draw_plinth(meshes, a, b, floor, sole, view, site, basement_windows, entry):
    if np.linalg.norm(b - a) < 1.2:
        return
    width, axis, normal = edge_frame(a, b)
    eye = np.asarray(view.eye) - a
    foot = np.clip(eye @ axis, 0, width)
    distance = np.hypot(np.linalg.norm(eye - foot * axis), view.elevation - floor)
    if distance * RELIEF_PIXELS > CAP_M * view.focal:
        return
    base = max(sole - floor, -BASEMENT_BAND_M if basement_windows else -1.0)
    top = TOP_M
    if entry is not None and entry.public_entry:
        threshold = 0 if entry.sill is None else entry.sill - floor
        clear = min(DISPLAY_SILL_M - SILL_MARGIN_M, threshold + PANEL_BASE_M)
        top = clear - JOINT_M - CAP_HEIGHT_M
        if top <= base:
            return
    for start, end in _frontage_runs(a, b, axis, normal, width, entry):
        if end - start < COURSE_M:
            continue
        ends = a + np.outer([start, end], axis)
        if site.clear_projection(ends, normal, CAP_M):
            windows = [
                (left - start, sill - floor, right - start, head - floor)
                for left, sill, right, head in basement_windows
                if left < end and right > start
            ]
            _stone_run(
                meshes, ends[0], axis, normal, end - start, floor, base, top, windows
            )


def _cut_blocks(spans, windows, low, high):
    """Follow jambs and leave room for the projecting ends of each sill."""
    if not windows:
        return spans
    gaps = []
    for left, sill, right, head in windows:
        if low >= head or high <= sill - SILL_MARGIN_M + JOINT_M:
            continue
        margin = JOINT_M + (SILL_MARGIN_M if low < sill else 0)
        gaps.append((left - margin, right + margin))
    if not gaps:
        return spans
    # Both the opening list and the courses run from left to right.
    blocks = []
    i = 0
    for start, end in spans:
        while i < len(gaps) and gaps[i][0] < end:
            left, right = gaps[i]
            if left - start >= JOINT_M:
                blocks.append((start, left))
            start = max(start, right)
            if right >= end:
                break
            i += 1
        if end - start >= JOINT_M:
            blocks.append((start, end))
    return blocks


def _stone_run(meshes, origin, axis, normal, width, floor, base, top, windows):
    count = max(1, round(width / 1.05))
    pitch = width / count
    for row in range(int(np.ceil((TOP_M - base) / COURSE_M))):
        bed = TOP_M - row * COURSE_M
        high = min(top, bed)
        low = max(base, bed - COURSE_M + JOINT_M)
        if high - low < JOINT_M:
            continue
        cuts = np.linspace(0, width, count + 1)
        if row % 2:
            cuts = np.r_[0, cuts[:-1] + pitch / 2, width]
        spans = np.column_stack((cuts[:-1], cuts[1:])) + [JOINT_M / 2, -JOINT_M / 2]
        spans[0, 0], spans[-1, 1] = 0, width
        spans = _cut_blocks(spans, windows, low, high)
        if not len(spans):
            continue
        block = members(spans, [[low, high]], -0.004, FACING_M)
        placed(meshes, "plinth stone", *block, origin, axis, normal, floor)
    coping = members([[0, width]], [[top, top + CAP_HEIGHT_M]], -0.004, CAP_M)
    placed(meshes, "street trim", *coping, origin, axis, normal, floor)
