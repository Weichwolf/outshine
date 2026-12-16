"""Fit a compact coffee service against the rear wall of a dining room."""

import numpy as np

from ..facade_geometry import members, placed

MODULE_M = 0.60
COUNTER_DEPTH_M = 0.62


def draw_sideboard(meshes, xy, centres, doorway, a, axis, normal, bottom, headroom):
    back = xy[2, 1]
    left, right = xy[0, 0] + 0.06, xy[1, 0] - 0.06

    # Align with a seated bay, keeping the door axis open through the room.
    def half_width(u):
        if doorway is None:
            return min(u - left, right - u)
        if u < doorway[0]:
            return min(u - left, doorway[0] - u)
        return min(u - doorway[2], right - u)

    centre = max(centres, key=half_width)
    count = min(5, int(2 * half_width(centre) / MODULE_M))
    if count < 3 or headroom < 2.18:
        return
    half = count * MODULE_M / 2

    def fit(material, spans, levels, start, end):
        part = members(np.asarray(spans) + centre, levels, back + start, back + end)
        placed(meshes, material, *part, a, axis, normal, bottom)

    run = [[-half, half]]
    timber = "interior joinery"
    steel = "stainless steel"
    iron = "painted iron"
    edges = np.linspace(-half, half, count + 1)
    fronts = np.column_stack((edges[:-1] + 0.006, edges[1:] - 0.006))
    fit(iron, [[-half + 0.05, half - 0.05]], [[0, 0.10]], 0.01, 0.48)
    fit(timber, run, [[0.10, 0.87]], 0.01, 0.55)
    fit("timber louvre", fronts, [[0.10, 0.84]], 0.55, 0.58)
    fit("balustrade limestone", run, [[0.87, 0.91]], 0.01, COUNTER_DEPTH_M)

    if doorway is None:
        # A stepped display leaves the outer end clear for serving.
        fit(timber, [[-half + 0.10, 0.32]], [[0.91, 1.03]], 0.06, 0.35)
        fit(timber, [[-half + 0.10, 0.32]], [[1.03, 1.15]], 0.06, 0.20)
        fit(timber, run, [[1.72, 1.76]], 0, 0.25)
        return

    # Twin group heads under a raised boiler housing, above a drip tray.
    fit(steel, [[-0.36, 0.36]], [[0.91, 0.95], [1.22, 1.37]], 0.06, 0.53)
    fit(iron, [[-0.34, 0.34]], [[0.95, 1.22]], 0.06, 0.22)
    fit(steel, [[-0.19, -0.10], [0.10, 0.19]], [[1.15, 1.22]], 0.29, 0.38)
    fit(iron, [[-0.16, -0.13], [0.13, 0.16]], [[1.16, 1.19]], 0.38, 0.55)

    fit(timber, run, [[1.58, 1.62], [1.98, 2.02]], 0, 0.25)
    for index, x in enumerate(edges[:-1] + MODULE_M / 2):
        if index % 3 == 1:
            continue
        jars = [[x - 0.20, x - 0.04], [x + 0.04, x + 0.20]]
        top = 1.81 + 0.05 * (index % 3)
        fit(steel, jars, [[1.62, top]], 0.04, 0.20)
        fit(timber, jars, [[top, top + 0.025]], 0.04, 0.20)
