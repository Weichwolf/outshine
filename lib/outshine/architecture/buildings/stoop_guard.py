"""Continuous landing and stair guards seated on the built treads."""

import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member

from .entrances import APPROACH_WIDTH_M, TREAD_DEPTH_M, entrance_treads
from .facade import members, placed
from .guards import MAX_SPACING_M, POST_M
from .stoop_lighting import draw_stoop_luminaire

STOOP_HANDRAIL_HEIGHT_M = 0.92
STOOP_HANDRAIL_INSET_M = 0.12


def _pickets(treads, outward):
    # Split each going into equal bays with a post at its centre.
    bays = int(np.ceil(TREAD_DEPTH_M / MAX_SPACING_M))
    bays += 1 - bays % 2
    pitch = TREAD_DEPTH_M / bays
    first, last = outward
    landing = np.linspace(
        -POST_M / 2, first, 1 + int(np.ceil((first + POST_M / 2) / MAX_SPACING_M))
    )[1:-1]
    flight = first + np.arange(1, (len(treads) - 1) * bays) * pitch
    stations = np.r_[landing, flight]
    points, faces = members(
        stations[:, None] + np.array([-0.5, 0.5]) * POST_M,
        [[0, 1]],
        -POST_M / 2,
        POST_M / 2,
    )
    ends = np.array([end for _, end, _ in treads])
    drops = np.array([drop for _, _, drop in treads])
    upper = points[:, 1] == 1
    points[upper, 1] = STOOP_HANDRAIL_HEIGHT_M - np.interp(
        points[upper, 0], [first, last], [0, drops[-1]]
    )
    points[~upper, 1] = -drops[np.searchsorted(ends, points[~upper, 0])]
    return points, faces


def draw_stoop_guard(meshes, front, a, axis, normal, bottom, entrance_light_seats):
    treads = tuple(entrance_treads(bottom - front.ground, front.risers))
    if len(treads) < 3:
        return
    inset = APPROACH_WIDTH_M / 2 - STOOP_HANDRAIL_INSET_M
    outward = np.array([treads[0][1], treads[-1][1]]) - TREAD_DEPTH_M / 2
    heights = bottom - np.array([treads[0][2], treads[-1][2]])
    transverse = np.r_[axis, 0.0]
    bars, faces = _pickets(treads, outward)
    for side in (-inset, inset):
        centre = a + (front.station + side) * axis
        seats = np.c_[centre + outward[:, None] * normal, heights]
        tops = seats + [0.0, 0.0, STOOP_HANDRAIL_HEIGHT_M]
        placed(meshes, "painted iron", bars, faces, centre, normal, -axis, bottom)
        wall = np.r_[centre, tops[0, 2]]
        rectangular_member(
            meshes, wall, tops[0], transverse, 0.044, 0.045, "painted iron"
        )
        rectangular_member(meshes, *tops, transverse, 0.044, 0.045, "painted iron")
        for seat, top in zip(seats, tops, strict=True):
            rectangular_member(
                meshes,
                seat - [0.0, 0.0, 0.004],
                seat + [0.0, 0.0, 0.014],
                transverse,
                0.09,
                0.09,
                "painted iron",
            )
            rectangular_member(
                meshes, seat, top, transverse, 0.035, 0.035, "painted iron"
            )
        if side > 0 and front.public_entry and entrance_light_seats is not None:
            target = a + front.station * axis + (treads[-1][1] + 0.23) * normal
            if front.approach.covers(shapely.Point(target)):
                entrance_light_seats.append(
                    draw_stoop_luminaire(
                        meshes, seats[-1], transverse, normal, (*target, front.ground)
                    )
                )
