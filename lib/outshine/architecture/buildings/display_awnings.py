"""Cantilevered canvas shades above sun-exposed shop windows."""

import numpy as np
import shapely

from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M

from .building_use import DINING_USES
from .entrance_canopies import CANOPY_WIDTH_M
from .facade_geometry import members, placed
from .facade_site import solar_exposure

SLOPE = 0.28
HEM_M = 0.12
CASE_M = 0.14
FABRIC_M = 0.008


def draw_display_awnings(
    meshes, site, ground, displays, clear, a, axis, normal, bottom
):
    if not displays or site is None or site.latitude is None or ground is None:
        return
    sun = solar_exposure(site.latitude, normal)
    if sun < 0.3:
        return
    for (left, _, right, head), use in displays.items():
        width = right - left
        gap = CANOPY_WIDTH_M / 2 + 0.06
        if width < 1.5 or (
            site.entrance is not None and left - gap < site.entrance < right + gap
        ):
            continue
        reach = min(0.45 * width, 0.7 + 0.7 * sun)
        ends = a + np.outer([left, right], axis)
        projection = reach + FABRIC_M
        if not site.clear_projection(ends, normal, projection):
            continue
        apron = shapely.Polygon(np.vstack((ends, ends[::-1] + projection * normal)))
        levels = ground.height_range(apron)
        if levels is None:
            continue
        edge = max(0, levels[1] - bottom) + PEDESTRIAN_HEADROOM_M + HEM_M
        mount = max(head + 0.12, edge + SLOPE * reach)
        if not clear.covers(shapely.box(left, head, right, mount + CASE_M / 2)):
            continue
        stripe = "ochre canvas" if use in DINING_USES else "pine canvas"
        for material, points, faces in _awning(width, reach, stripe):
            placed(
                meshes, material, points, faces, ends[0], axis, normal, bottom + mount
            )


def _awning(width, reach, stripe):
    span = [[0, width]]
    yield "painted iron", *members(span, [[-CASE_M / 2, CASE_M / 2]], 0, 0.13)
    arms = [[0.04, 0.08], [width - 0.08, width - 0.04]]
    rails, faces = members(arms, [[-0.05, -FABRIC_M]], 0.10, reach)
    rails[:, 1] -= SLOPE * rails[:, 2]
    yield "painted iron", rails, faces
    fall = SLOPE * reach
    yield "painted iron", *members(span, [[-fall - 0.055, -fall]], reach - 0.04, reach)
    count = 2 * round(width / 0.48) + 1
    breaks = np.linspace(0, width, count + 1)
    panels = np.column_stack((breaks[:-1], breaks[1:]))
    for fabric, strips in ((stripe, panels[::2]), ("awning canvas", panels[1::2])):
        cloth, faces = members(strips, [[-FABRIC_M, 0]], 0.12, reach)
        cloth[:, 1] -= SLOPE * cloth[:, 2]
        yield fabric, cloth, faces
        yield (
            fabric,
            *members(strips, [[-fall - HEM_M, -fall]], reach, reach + FABRIC_M),
        )
