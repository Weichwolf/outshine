"""Build daylit rooms behind neighboring fitted window openings."""

from itertools import pairwise

import numpy as np
import shapely

from ..facade import BAY_PITCH_M, clipped_wall, face_grid, members, placed
from .curtains import draw_curtains
from .entrance_lighting import EntranceLightSeat

WINDOW_RECESS_M = 0.135
MAX_ROOM_WINDOWS = 3


def _room_outline(openings, a, axis, normal, footprint, recess, other_walls):
    left, right = openings[0][0] - 0.25, openings[-1][2] + 0.25
    near = -recess
    for back in (-3.0, -2.3, -1.65):
        xy = np.array([[left, near], [right, near], [right, back], [left, back]])
        room = shapely.Polygon(a + xy[:, :1] * axis + xy[:, 1:] * normal)
        if footprint.contains_properly(room) and (
            other_walls is None or not other_walls.dwithin(room, -back)
        ):
            return xy
    return None


def _neighboring(openings):
    centres = [(opening[0] + opening[2]) / 2 for opening in openings]
    return all(right - left <= 1.25 * BAY_PITCH_M for left, right in pairwise(centres))


def _draw_room(meshes, xy, openings, a, axis, normal, bottom, ceiling, doorway, storey):
    floor_level = 0.015 if doorway is None else doorway[1]
    floor = np.column_stack((xy[:, 0], np.full(4, floor_level), xy[:, 1]))
    upper = floor.copy()
    upper[:, 1] = ceiling
    vertices = np.vstack((floor, upper))
    quads = np.array([[0, 3, 7, 4], [3, 2, 6, 7], [2, 1, 5, 6], [7, 6, 5, 4]])
    room_faces = quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    placed(meshes, "interior plaster", vertices, room_faces, a, axis, normal, bottom)
    placed(meshes, "interior floor", floor, face_grid(1), a, axis, normal, bottom)

    left, right, near, back = xy[0, 0], xy[1, 0], xy[0, 1], xy[2, 1]
    lining, faces = clipped_wall(
        shapely.box(left, floor_level, right, ceiling),
        [shapely.box(*opening) for opening in openings],
    )
    lining[:, 2] = near
    placed(meshes, "interior plaster", lining, faces[:, ::-1], a, axis, normal, bottom)

    if doorway is None:
        for opening in openings:
            draw_curtains(
                meshes,
                opening,
                a,
                axis,
                normal,
                bottom,
                floor_level,
                ceiling,
                near,
                storey,
            )

    joinery_top = (
        floor_level + 0.46
        if doorway is not None
        else (1.18 if len(openings) > 1 else 0.69)
    )
    cabinet = members(
        [[right - min(right - left - 0.24, 2.1), right - 0.12]],
        [[floor_level, joinery_top]],
        back + 0.06,
        back + 0.41,
    )
    placed(meshes, "interior joinery", *cabinet, a, axis, normal, bottom)


def draw_window_rooms(
    meshes,
    openings,
    a,
    axis,
    normal,
    bottom,
    height,
    footprint,
    *,
    recess=WINDOW_RECESS_M,
    other_walls=None,
    doorway=None,
    storey=0,
    entrance_light_seats=None,
):
    if footprint is None:
        return frozenset()
    underside = height - 0.12
    pending = sorted(opening for opening in openings if underside > opening[3] + 0.02)
    if not pending:
        return frozenset()
    ceiling = min(underside, max(3.0, max(opening[3] for opening in pending) + 0.12))
    glazed = set()
    occupied_right = -np.inf
    first = 0
    while first < len(pending):
        limit = min(len(pending), first + MAX_ROOM_WINDOWS)
        for stop in range(limit, first, -1):
            group = pending[first:stop]
            if not _neighboring(group):
                continue
            outline = _room_outline(
                group, a, axis, normal, footprint, recess, other_walls
            )
            if outline is not None and outline[0, 0] >= occupied_right:
                _draw_room(
                    meshes,
                    outline,
                    group,
                    a,
                    axis,
                    normal,
                    bottom,
                    ceiling,
                    doorway if doorway in group else None,
                    storey,
                )
                if entrance_light_seats is not None and doorway in group:
                    station = (doorway[0] + doorway[2]) / 2
                    depth = (outline[0, 1] + outline[2, 1]) / 2
                    seat = a + station * axis + depth * normal
                    entrance_light_seats.append(
                        EntranceLightSeat((*seat, bottom + ceiling), tuple(axis))
                    )
                glazed.update(group)
                occupied_right = outline[1, 0]
                first = stop
                break
        else:
            first += 1
    return frozenset(glazed)
