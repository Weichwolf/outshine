"""Window-side desks facing a teaching wall or individual screens."""

from dataclasses import dataclass

import numpy as np

from outshine.materials.palette import ENTRANCE_LIGHT_LENS

from ..facade_geometry import members, placed
from . import bookcases
from .placement import Furnishing

DESK_DEPTH_M = 0.72
CHAIR_ZONE_M = 0.86
AISLE_M = 0.92


@dataclass(frozen=True, slots=True)
class TaskLight:
    position: tuple[float, float, float]
    intensity_cd: float


def draw_workspace(
    meshes, xy, a, axis, normal, floor, headroom, use, lights=None, *, variant=0
):
    left, right, near, back = xy[0, 0], xy[1, 0], xy[0, 1], xy[2, 1]
    school = use == "school"
    width = right - left
    if headroom < 2.15 or width < 1.6:
        return

    def fit(material, spans, heights, start, end):
        part = members(spans, heights, start, end)
        placed(meshes, material, *part, a, axis, normal, floor)

    steel = "painted iron"
    wood = "interior joinery"
    if school:
        centre = (left + right) / 2
        half = min(1.8, width / 2 - 0.14)
        board = [[centre - half, centre + half]]
        fit(steel, board, [[0.83, 2.04]], back, back + 0.04)
        fit("ivory enamel", board, [[0.86, 2.01]], back + 0.04, back + 0.055)
        fit(wood, board, [[0.82, 0.86]], back + 0.04, back + 0.13)

    if near - back < CHAIR_ZONE_M + DESK_DEPTH_M + AISLE_M + 0.13:
        return
    half = 0.42 if school else 0.72
    pitch = 2 * half + (0.12 if school else 0.24)
    count = int((width - AISLE_M) / pitch)
    if not count:
        return
    centres = (left + right - AISLE_M) / 2 + pitch * (
        np.arange(count) - (count - 1) / 2
    )
    depth = near - CHAIR_ZONE_M
    if not school and depth - DESK_DEPTH_M - back >= AISLE_M + bookcases.DEPTH_M:
        modules = min(2 + variant % 3, int((width - AISLE_M) / bookcases.MODULE_M))
        span = modules * bookcases.MODULE_M
        height = min(headroom - 0.1, 2.1)
        case = Furnishing("bookcase", span, bookcases.DEPTH_M, height, AISLE_M)
        centre = left + span / 2 if variant & 4 else right - AISLE_M - span / 2
        origin = a + centre * axis + back * normal
        for name, part in bookcases.case_mesh(case, variant % 5).items():
            placed(meshes, name, *part, origin, axis, normal, floor)

    if lights is not None:
        # Divide the desk run into fields with overlapping pools of light.
        height = headroom - 0.08
        distance = height - 0.75
        fields = max(1, round(count * pitch / (1.5 * distance)))
        stations = centres.mean() + (np.arange(fields) - (fields - 1) / 2) * (
            count * pitch / fields
        )
        offset = depth - DESK_DEPTH_M / 2
        housing = stations[:, None] + [-0.54, 0.54]
        fit("frame", housing, [[height + 0.03, headroom]], offset - 0.16, offset + 0.16)
        fit(
            ENTRANCE_LIGHT_LENS,
            housing + [0.03, -0.03],
            [[height + 0.02, height + 0.03]],
            offset - 0.13,
            offset + 0.13,
        )
        for station in stations:
            seat = a + station * axis + offset * normal
            lights.append(TaskLight((*seat, floor + height), 500 * distance**2))

    def row(material, spans, heights, start, end):
        runs = (centres[:, None, None] + np.asarray(spans)).reshape(-1, 2)
        fit(material, runs, heights, depth + start, depth + end)

    row(wood, [[-half, half]], [[0.71, 0.75]], -DESK_DEPTH_M, 0)
    for z in (-0.68, -0.08):
        row(
            steel,
            [[-half + 0.04, -half + 0.08], [half - 0.08, half - 0.04]],
            [[0, 0.71]],
            z,
            z + 0.04,
        )
    for z in (0.12, 0.51):
        row(steel, [[-0.21, -0.17], [0.17, 0.21]], [[0, 0.42]], z, z + 0.04)
    row("timber louvre", [[-0.22, 0.22]], [[0.42, 0.46]], 0.11, 0.56)
    row(steel, [[-0.19, -0.16], [0.16, 0.19]], [[0.46, 0.71]], 0.52, 0.55)
    row("timber louvre", [[-0.22, 0.22]], [[0.71, 0.91]], 0.52, 0.56)
    if not school:
        row("frame", [[-0.21, 0.21]], [[0.75, 0.77]], -0.26, -0.11)
        displays = []
        for i, centre in enumerate(centres):
            dual = (variant >> (i % 32)) & 1
            displays.extend((centre - 0.33, centre + 0.33) if dual else (centre,))

        def screens(material, half_width, heights, start, end):
            spans = np.asarray(displays)[:, None] + [-half_width, half_width]
            fit(material, spans, heights, depth + start, depth + end)

        screens(steel, 0.14, [[0.75, 0.77]], -0.67, -0.43)
        screens(steel, 0.04, [[0.77, 0.94]], -0.60, -0.55)
        screens(steel, 0.32, [[0.94, 1.33]], -0.61, -0.56)
        screens("green enamel", 0.30, [[0.96, 1.31]], -0.56, -0.55)
