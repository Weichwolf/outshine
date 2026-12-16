"""Fit one daylit room across adjoining upper-storey window bays."""

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import shapely

from ..facade_coverage import FacadeRepeat
from ..facade_geometry import clipped_wall, face_grid, placed
from ..facade_layout import opening_axes
from ..recessed_facades import RecessPlan
from . import FINISHED_FLOOR_M
from .bookcases import draw_bookcase, fit_bookcase
from .curtains import HEM_RIPPLE_M, TRACK_OFFSET_M, draw_curtains
from .window_views import MIN_JAMB_M, ROOM_JAMB_M, room_strips


@dataclass
class _Wall:
    emit: Callable
    band: FacadeRepeat
    eligible: np.ndarray
    bottom: float
    facing: bool
    curtains: bool = True
    shared: set = field(default_factory=set)


class CornerRooms:
    def __init__(self, polygon):
        self.polygon = polygon
        self.walls = {}

    def add(self, side, *args):
        self.walls[side] = _Wall(*args)

    def draw(self, meshes):
        ring = np.asarray(self.polygon.exterior.coords)
        edges = np.stack((ring[:-1], ring[1:]), axis=1)
        occupied = []
        for side, current in self.walls.items():
            prior = (side - 1) % len(edges)
            previous = self.walls.get(prior)
            if previous is None or not (previous.facing or current.facing):
                continue
            last = previous.band.columns - 1
            if not previous.eligible[last] or not current.eligible[0]:
                continue
            plan = _fit(self.polygon, edges, side, prior, current.band, previous.band)
            if plan is None:
                continue
            room = shapely.Polygon(plan[0])
            if any(room.intersects(other) for other in occupied):
                continue
            occupied.append(room)
            previous.shared.add(last)
            current.shared.add(0)
            _draw(meshes, current, *plan)
        for wall in self.walls.values():
            wall.emit(wall.shared)


def _fit(polygon, edges, side, prior, outgoing, incoming):
    origin = edges[side, 0]
    rays = np.array([edges[side, 1], edges[prior, 0]]) - origin
    rays /= np.linalg.norm(rays, axis=1)[:, None]
    u, v = rays
    sine = u[0] * v[1] - u[1] * v[0]
    if sine <= 0:
        return None
    recess = RecessPlan(outgoing).depth_m
    corner = origin + (u + v) * (recess / sine)
    offset = rays @ (corner - origin)
    pitch = np.array([outgoing.cell_size_m[0], incoming.cell_size_m[0]])
    start = pitch * (1 - outgoing.opening_width) / 2 - offset
    end = pitch * (1 + outgoing.opening_width) / 2 - offset
    lengths = end + np.minimum(ROOM_JAMB_M, start)
    if np.any(start < MIN_JAMB_M):
        return None
    du, dv = rays * lengths[:, None]
    back = np.linalg.solve(rays, lengths)
    xy = corner + np.array([[0, 0], du, back, dv])
    # Keep the whole room inside each end bay, clear of adjacent room jambs.
    projections = (xy - origin) @ rays.T
    if np.any(projections < 0) or np.any(projections > pitch - MIN_JAMB_M):
        return None
    room = shapely.Polygon(xy)
    if (
        not room.is_valid
        or not room.equals(room.convex_hull)
        or not polygon.contains_properly(room)
        or room.intersects(room_strips(np.delete(edges, [side, prior], axis=0)))
    ):
        return None
    spans = ((start[0], end[0]), (lengths[1] - end[1], lengths[1] - start[1]))
    track_clearance = np.all(start * sine >= TRACK_OFFSET_M + HEM_RIPPLE_M)
    return xy, spans, track_clearance


def _draw(meshes, wall, xy, spans, track_clearance):
    band = wall.band
    _, height = band.cell_size_m
    sill, head = opening_axes(band)[1][0]
    ceiling = min(height - 0.12, max(3.0, head + 0.12))
    floor = np.column_stack((xy, np.full(4, FINISHED_FLOOR_M)))
    upper = np.column_stack((xy, np.full(4, ceiling)))
    shell = np.vstack((floor, upper))
    quads = np.array([[1, 5, 6, 2], [2, 6, 7, 3], [7, 6, 5, 4]])
    bookcase = fit_bookcase(xy, ceiling)
    for row in range(band.rows):
        bottom = wall.bottom + row * height
        if bookcase is not None:
            draw_bookcase(meshes, bookcase, bottom, row)
        rise = [0, 0, bottom]
        meshes.add("interior floor", floor + rise, face_grid(1))
        meshes.add(
            "interior plaster",
            shell + rise,
            quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3),
        )
        for (left, right), a, b in zip(
            spans, (xy[0], xy[3]), (xy[1], xy[0]), strict=True
        ):
            width = np.linalg.norm(b - a)
            axis = (b - a) / width
            normal = axis[::-1] * [1, -1]
            opening = (left, sill, right, head)
            lining, faces = clipped_wall(
                shapely.box(0, FINISHED_FLOOR_M, width, ceiling),
                [shapely.box(*opening)],
            )
            placed(
                meshes,
                "interior plaster",
                lining,
                faces[:, ::-1],
                a,
                axis,
                normal,
                bottom,
            )
            if not (wall.curtains and track_clearance):
                continue
            draw_curtains(
                meshes,
                opening,
                a,
                axis,
                normal,
                bottom,
                FINISHED_FLOOR_M,
                ceiling,
                0,
                row,
            )
