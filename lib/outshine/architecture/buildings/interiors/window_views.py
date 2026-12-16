"""Build daylit rooms behind neighboring fitted window openings."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from ..building_use import RETAIL_USES
from ..facade_geometry import clipped_wall, face_grid, members, placed
from ..facade_layout import (
    BAY_PITCH_M,
    MIN_WINDOW_WALL_M,
    RIBBON,
    STANDARD,
    WINDOW_RECESS_M,
)
from . import FINISHED_FLOOR_M
from .bookcases import draw_rear_bookcase
from .curtains import TRACK_OFFSET_M, draw_curtains, draw_roller
from .dining import draw_dining
from .entrance_lighting import EntranceLightSeat
from .living import draw_living_room
from .retail import draw_display
from .window_cover import curtain_seed
from .workspaces import draw_workspace

MAX_ROOM_WINDOWS = 3
ROOM_JAMB_M = 0.25
MIN_JAMB_M = 0.06
ROOM_DEPTHS_M = (3.0, 2.3, 1.65)
MAX_ROOM_DEPTH_M = max(ROOM_DEPTHS_M)


@dataclass(frozen=True, slots=True)
class RoomClearance:
    width: float
    reserved: shapely.Geometry
    preceding: shapely.Geometry | None = None
    following: shapely.Geometry | None = None
    opposite: shapely.Geometry | None = None

    def fits(self, room, recess, depth):
        if self.preceding is not None and self.preceding.dwithin(room, recess):
            return False
        if not self.reserved.intersects(room):
            return True
        # Keep the next corner reserved. Elsewhere both rooms can share a
        # narrow wing if each stays closer to its own wall than to the other.
        return (
            depth < MAX_ROOM_DEPTH_M
            and self.opposite is not None
            and (self.following is None or not self.following.intersects(room))
            and not self.opposite.dwithin(room, depth + 2 * MIN_JAMB_M)
        )


def room_strips(segments):
    """Reserve potential rooms inward from walls wide enough for a window."""
    strips, _ = _window_wall_strips(segments)
    return shapely.GeometryCollection(strips)


def _window_wall_strips(segments, frontage=None):
    runs = segments[:, 1] - segments[:, 0]
    lengths = np.linalg.norm(runs, axis=1)
    usable = lengths > MIN_WINDOW_WALL_M
    if frontage is not None:
        usable &= shapely.covers(frontage, shapely.linestrings(segments))
    spans = segments[usable]
    inward = runs[usable, ::-1] * [-1, 1] / lengths[usable, None]
    back = spans[:, ::-1] + MAX_ROOM_DEPTH_M * inward[:, None]
    return shapely.polygons(np.concatenate((spans, back), axis=1)), usable


def room_clearance(footprint, a, b, frontage=None):
    """Each complete exterior edge owns its start corner and yields the end."""
    ring = np.asarray(footprint.exterior.coords)
    edges = np.flatnonzero((ring[:-1] == a).all(axis=1) & (ring[1:] == b).all(axis=1))
    width = np.linalg.norm(b - a)
    if len(edges) != 1:
        return RoomClearance(
            width,
            footprint.boundary.difference(shapely.LineString((a, b))).buffer(
                MAX_ROOM_DEPTH_M
            ),
        )
    remaining = np.roll(ring[:-1], -int(edges[0]) - 1, axis=0)[:-1]
    segments = np.stack((remaining[:-1], remaining[1:]), axis=1)
    strips, usable = _window_wall_strips(segments, frontage)
    return RoomClearance(
        width,
        shapely.GeometryCollection(strips),
        preceding=shapely.LineString((remaining[-1], a)),
        following=strips[0] if usable[0] else None,
        opposite=shapely.LineString(remaining[1:]) if len(segments) > 1 else None,
    )


def _room_outline(openings, a, axis, normal, footprint, recess, clearance):
    for jamb in (ROOM_JAMB_M, MIN_JAMB_M) if clearance is not None else (ROOM_JAMB_M,):
        left, right = openings[0][0] - jamb, openings[-1][2] + jamb
        outline = _fit_room(left, right, a, axis, normal, footprint, recess, clearance)
        if outline is not None:
            return outline
    return None


def _fit_room(left, right, a, axis, normal, footprint, recess, clearance):
    near = -recess
    if clearance is not None and (left < 0 or right > clearance.width):
        return None
    for depth in ROOM_DEPTHS_M:
        back = -depth
        xy = np.array([[left, near], [right, near], [right, back], [left, back]])
        room = shapely.Polygon(a + xy[:, :1] * axis + xy[:, 1:] * normal)
        if clearance is not None and not clearance.fits(room, recess, depth):
            continue
        if footprint.contains_properly(room):
            return xy
    return None


def _neighboring(openings):
    centres = [(opening[0] + opening[2]) / 2 for opening in openings]
    return all(right - left <= 1.25 * BAY_PITCH_M for left, right in pairwise(centres))


def _draw_room(
    meshes,
    xy,
    openings,
    a,
    axis,
    normal,
    bottom,
    ceiling,
    doorway,
    storey,
    family,
    display_windows,
    lights,
):
    floor_level = FINISHED_FLOOR_M if doorway is None else doorway[1]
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

    displays = [item for item in openings if item in display_windows]
    if displays and display_windows[displays[0]] in RETAIL_USES:
        for opening in displays:
            draw_display(
                meshes,
                xy,
                opening,
                display_windows[opening],
                a,
                axis,
                normal,
                bottom + floor_level,
                ceiling - floor_level,
            )
    elif displays:
        draw_dining(
            meshes,
            xy,
            displays,
            doorway,
            a,
            axis,
            normal,
            bottom,
            floor_level,
            ceiling,
            lights,
        )
    elif family.workplace and doorway is None:
        for opening in openings:
            shade = curtain_seed(opening[0], opening[2], normal, storey)
            if shade % 3 == 0:
                draw_roller(
                    meshes,
                    opening,
                    a,
                    axis,
                    normal,
                    bottom,
                    ceiling,
                    near - TRACK_OFFSET_M,
                    shade,
                )
        draw_workspace(
            meshes,
            xy,
            a,
            axis,
            normal,
            bottom + floor_level,
            ceiling - floor_level,
            family.workplace,
            lights,
            variant=curtain_seed(left, right, normal, storey),
        )
        return
    if family.curtains and doorway is None:
        for opening in openings:
            if opening in display_windows:
                continue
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

    if displays:
        return
    if family.curtains and doorway is None:
        sliders = [
            (lo + hi) / 2 for lo, sill, hi, _ in openings if sill == FINISHED_FLOOR_M
        ]
        if sliders and draw_living_room(
            meshes,
            xy,
            sliders,
            a,
            axis,
            normal,
            bottom + floor_level,
            ceiling - floor_level,
            curtain_seed(left, right, normal, storey),
        ):
            return
    if (
        (family == RIBBON or storey < 0)
        and doorway is None
        and draw_rear_bookcase(
            meshes,
            xy,
            openings,
            a,
            axis,
            normal,
            bottom + floor_level,
            ceiling - floor_level,
            curtain_seed(left, right, normal, storey),
        )
    ):
        return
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
    clearance=None,
    doorway=None,
    storey=0,
    family=STANDARD,
    display_windows=None,
    excavations=None,
    lights=None,
):
    if footprint is None:
        return frozenset()
    if display_windows is None:
        display_windows = {}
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
                group, a, axis, normal, footprint, recess, clearance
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
                    family,
                    display_windows,
                    lights,
                )
                if lights is not None and doorway in group:
                    station = (doorway[0] + doorway[2]) / 2
                    depth = (outline[0, 1] + outline[2, 1]) / 2
                    seat = a + station * axis + depth * normal
                    lights.append(
                        EntranceLightSeat((*seat, bottom + ceiling), tuple(axis))
                    )
                if excavations is not None:
                    excavations.append(
                        shapely.Polygon(
                            a + outline[:, :1] * axis + outline[:, 1:] * normal
                        )
                    )
                glazed.update(group)
                occupied_right = outline[1, 0]
                first = stop
                break
        else:
            first += 1
    return frozenset(glazed)
