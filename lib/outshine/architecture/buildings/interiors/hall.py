"""One shared interior and transverse roof frames behind hall clerestories."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.mesh_members import rectangular_member
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from ..entrances import WALK_WIDTH_M, Frontage, _entry_strip, edge_frame
from ..facade import HALL_PITCH_M, FacadeView
from . import FINISHED_FLOOR_M
from .entrance_lighting import FIXTURE_LENGTH_M, FIXTURE_WIDTH_M, EntranceLightSeat
from .warehouse import draw_storage
from .window_views import WINDOW_RECESS_M

POST = 0.28
BEAM_DEPTH = 0.54
FLANGE_M = 0.022
CLEAR_AISLE_HEIGHT_M = 3.2
DECK_THICKNESS_M = 0.12


def hall_grid(plan):
    """Use the longest facade to align beams and daylight openings."""
    ring = np.asarray(plan.exterior.coords)
    edges = np.diff(ring, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    i = lengths.argmax()
    axis = edges[i] / lengths[i]
    inward = axis[::-1] * [-1, 1]
    local = (ring - ring[i]) @ np.stack((axis, inward)).T
    low, high = local.min(axis=0), local.max(axis=0)
    pitch = lengths[i] / max(1, round(lengths[i] / HALL_PITCH_M))
    stations = np.arange(np.ceil(low[0] / pitch), np.ceil(high[0] / pitch))
    return ring[i], axis, inward, pitch, stations, low[1], high[1]


def _runs(plan, access):
    origin, axis, inward, pitch, stations, start, end = hall_grid(plan)
    # A clipped end bearing may replace a row. Keep a walkable gap between posts.
    spacing = POST + WALK_WIDTH_M
    bays = int(np.ceil((end - start) / (2 * HALL_PITCH_M - spacing)))
    rows = np.linspace(start, end, bays + 1)[1:-1]
    starts = origin + np.outer(stations * pitch, axis)
    lines = shapely.linestrings(starts[:, None] + np.outer([start, end], inward))
    inset = plan.buffer(-WINDOW_RECESS_M - POST)
    if access is not None:
        inset = inset.difference(access.buffer(POST))
    for part in shapely.get_parts(shapely.intersection(lines, inset)):
        if part.geom_type == "LineString" and part.length >= spacing + POST:
            a, b = np.array(part.coords)[[0, -1]]
            first, last = (np.array([a, b]) - origin) @ inward
            ends = first + POST / 2, last - POST / 2
            inside = rows[(rows > ends[0] + spacing) & (rows < ends[1] - spacing)]
            offsets = np.r_[ends[0], inside, ends[1]] - first
            yield axis, a, b, a + np.outer(offsets, inward)


def _girder_section():
    half, web = POST / 2, 0.006
    depth, flange = BEAM_DEPTH, FLANGE_M
    lower = np.array(
        [
            [-half, 0],
            [half, 0],
            [half, flange],
            [web, flange],
            [-web, flange],
            [-half, flange],
        ]
    )
    section = np.vstack((lower, [0, depth] - lower))
    cap = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 5)]
    cap += [(a + 6, b + 6, c + 6) for a, b, c in cap]
    # Join the flange edges with the web in perimeter order.
    order = np.array([0, 1, 2, 3, 10, 11, 6, 7, 8, 9, 4, 5])
    cap += [(4, 3, 10), (4, 10, 9)]
    sides = []
    for a, b in zip(order, np.roll(order, -1), strict=True):
        sides.extend(((b, a, a + 12), (b, a + 12, b + 12)))
    return section, np.array(cap), np.array(sides)


_GIRDER, _CAP, _SIDES = _girder_section()


def _girder(meshes, transverse, a, b, posts, floor, ceiling):
    bearing = ceiling - BEAM_DEPTH
    spans = np.linalg.norm(np.diff(posts, axis=0), axis=1)
    # Keep the upper flange level. Size the haunch for the longer adjoining bay.
    extra = np.clip(
        spans / 12 - BEAM_DEPTH,
        0,
        min(BEAM_DEPTH, max(0, bearing - floor - CLEAR_AISLE_HEIGHT_M)),
    )
    extra[extra < FLANGE_M] = 0
    drops = np.maximum(np.r_[0, extra], np.r_[extra, 0])
    stations = [a]
    depths = [drops[0]]
    for i, span in enumerate(spans):
        direction = (posts[i + 1] - posts[i]) / span
        for point, sign, drop in (
            (posts[i], 1, drops[i]),
            (posts[i + 1], -1, drops[i + 1]),
        ):
            if drop <= 0:
                continue
            face = point + sign * direction * POST / 2
            toe = face + sign * direction * min(3 * drop, (span - POST) / 3)
            stations.extend((face, toe) if sign > 0 else (toe, face))
            depths.extend((drop, 0) if sign > 0 else (0, drop))
    stations.append(b)
    depths.append(drops[-1])
    ring = np.outer(_GIRDER[:, 0], transverse)
    ring[:, 2] = bearing + _GIRDER[:, 1]
    rings = np.broadcast_to(ring, (len(stations), *ring.shape)).copy()
    rings[:, :, :2] += np.asarray(stations)[:, None, :]
    rings[:, :6, 2] -= np.asarray(depths)[:, None]
    offsets = np.arange(len(stations) - 1)[:, None, None] * len(ring)
    sides = (_SIDES + offsets).reshape(-1, 3)
    end = _CAP[:, ::-1] + (len(stations) - 1) * len(ring)
    meshes.add("painted iron", rings.reshape(-1, 3), np.vstack((_CAP, end, sides)))
    return bearing - drops


def _frame(meshes, plan, floor, ceiling, access):
    runs = tuple(_runs(plan, access))
    for axis, a, b, posts in runs:
        transverse = np.r_[axis, 0.0]
        seats = _girder(meshes, transverse, a, b, posts, floor, ceiling)
        for point, bearing in zip(posts, seats, strict=True):
            rectangular_member(
                meshes,
                np.r_[point, floor],
                np.r_[point, bearing],
                transverse,
                POST,
                POST,
                "street trim",
            )
    return runs


@dataclass(slots=True)
class HallInterior:
    plan: shapely.Polygon
    front: Frontage | None
    service_bays: shapely.Geometry | None = None
    floor_plan: shapely.Geometry | None = None
    rooflights: shapely.Geometry | None = None
    roof_obstacles: shapely.Geometry | None = None
    storage: tuple[int, FacadeView] | None = None
    stair_access: shapely.Geometry | None = None

    def shell(self, meshes, bottom, deck):
        ceiling = deck - DECK_THICKNESS_M
        if self.floor_plan is not None:
            return ceiling
        access = None
        floor = bottom + FINISHED_FLOOR_M
        if self.front is not None:
            entry = self.front
            start, end = np.asarray(self.plan.exterior.coords)[
                entry.side : entry.side + 2
            ]
            _, along, outward = edge_frame(start, end)
            access = _entry_strip(
                start + along * entry.station, along, -outward, 0, 3, 2
            )
            if entry.public_entry and (
                entry.sill is None or abs(entry.sill - bottom) <= CONTACT_TOLERANCE_M
            ):
                floor = bottom
        floor_plan = self.plan
        if self.service_bays is not None:
            floor_plan = self.plan.difference(self.service_bays)
            landing = self.service_bays.buffer(3, join_style="mitre")
            access = landing if access is None else access.union(landing)
        add_polygon_cap(meshes, "interior floor", floor_plan, lambda xy: floor)
        add_polygon_cap(
            meshes,
            "interior plaster",
            self.plan
            if self.rooflights is None
            else self.plan.difference(self.rooflights),
            lambda xy: ceiling,
            underside=True,
        )
        if self.stair_access is not None:
            access = (
                self.stair_access if access is None else access.union(self.stair_access)
            )
        runs = _frame(meshes, self.plan, floor, ceiling, access)
        if self.storage is not None:
            seed, view = self.storage
            draw_storage(
                meshes,
                self.plan,
                runs,
                access,
                floor,
                ceiling - 2 * BEAM_DEPTH,
                seed,
                POST,
                view,
            )
        self.floor_plan = floor_plan
        return ceiling

    def glaze(self, meshes, openings, a, axis, normal, bottom, height, doorway, lights):
        accepted = set()
        for opening in openings:
            left, _, right, _ = opening
            centre = a + axis * ((left + right) / 2)
            reveal = _entry_strip(
                centre, axis, -normal, 0.001, WINDOW_RECESS_M, right - left
            )
            if self.plan.covers(reveal):
                accepted.add(opening)
        if not accepted:
            return accepted
        ceiling = self.shell(meshes, bottom, bottom + height)
        if doorway in accepted and lights is not None:
            xy = a + axis * ((doorway[0] + doorway[2]) / 2) - normal * 1.5
            seat = _entry_strip(
                xy,
                axis,
                normal,
                -FIXTURE_WIDTH_M / 2,
                FIXTURE_WIDTH_M / 2,
                FIXTURE_LENGTH_M,
            )
            if self.plan.covers(seat) and (
                self.service_bays is None or self.service_bays.disjoint(seat)
            ):
                lights.append(EntranceLightSeat((*xy, ceiling), tuple(axis)))
        return accepted
