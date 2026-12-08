"""Draw the street storey, recessed entries and low elevations."""

from itertools import pairwise

import numpy as np
import shapely
from shapely.affinity import translate

from outshine.architecture.buildings.entrances import (
    APPROACH_DEPTH_M,
    APPROACH_WIDTH_M,
    ENTRY_SLAB_DEPTH_M,
    TREAD_DEPTH_M,
    door_opening,
    edge_frame,
)
from outshine.architecture.buildings.facade import (
    BAY_PITCH_M,
    RELIEF_PIXELS,
    bay_detail,
    clipped_wall,
    face_grid,
    members,
    opening_area,
    placed,
    rectangles,
)
from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.materials.palette import WINDOW_GLAZING

from .interiors.window_views import WINDOW_RECESS_M, draw_window_rooms


def front_windows(width, height, door):
    for low, high in ((0.85, door - 1.35), (door + 1.35, width - 0.85)):
        span = high - low
        if span < 1.08:
            continue
        count = max(1, int(span / 2.15))
        pitch = span / count
        for x in low + (np.arange(count) + 0.5) * pitch:
            half = min(0.92, pitch * 0.38)
            yield x - half, 1.05, x + half, min(2.20, height - 0.65)


def opening_parts(opening, material, detail, *, continuous_floor=False):
    x0, z0, x1, z1 = opening
    depth = WINDOW_RECESS_M if detail else 0.0
    profile = rectangles([[x0, x1]], [[z0, z1]])[0]
    panel = np.column_stack((profile, np.full(4, -depth)))
    yield material, panel, face_grid(1)
    if detail:
        reveal = np.vstack((panel, np.column_stack((profile, np.zeros(4)))))
        sides = np.array([[0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])
        if continuous_floor:
            sides = sides[1:]
        yield "window sill", reveal, sides[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        vertical = [[x0, x0 + 0.055], [x1 - 0.055, x1]]
        if material in ("glass", WINDOW_GLAZING) and x1 - x0 >= 1.25:
            midpoint = (x0 + x1) / 2
            vertical.append([midpoint - 0.023, midpoint + 0.023])
        yield "frame", *members(vertical, [[z0, z1]], -depth, -0.045)
        yield "frame", *members([[x0, x1]], [[z1 - 0.055, z1]], -depth, -0.045)
        if material == "entrance door":
            latch = x1 - 0.19
            height = z0 + 1.03
            yield (
                "stainless steel",
                *members(
                    [[latch - 0.025, latch + 0.025]],
                    [[height - 0.12, height + 0.04]],
                    -depth,
                    -depth + 0.008,
                ),
            )
            yield (
                "stainless steel",
                *members(
                    [[latch - 0.012, latch + 0.012]],
                    [[height - 0.014, height + 0.014]],
                    -depth + 0.008,
                    -depth + 0.055,
                ),
            )
            yield (
                "stainless steel",
                *members(
                    [[latch - 0.13, latch + 0.012]],
                    [[height - 0.012, height + 0.012]],
                    -depth + 0.041,
                    -depth + 0.063,
                ),
            )


def entrance_steps(front, bottom):
    u = np.array(
        [front.station - APPROACH_WIDTH_M / 2, front.station + APPROACH_WIDTH_M / 2]
    )
    rise = bottom - front.ground
    count = int(np.ceil(rise / 0.165))
    depth = np.r_[0.0, APPROACH_DEPTH_M - np.arange(count - 1, -1, -1) * TREAD_DEPTH_M]
    for i, (begin, end) in enumerate(pairwise(depth)):
        height = -i * rise / count
        points = [
            [u[0], height, begin],
            [u[1], height, begin],
            [u[1], height, end],
            [u[0], height, end],
        ]
        skirt = [[x, -rise - ENTRY_SLAB_DEPTH_M, n] for x, _, n in points]
        faces = [
            [0, 2, 1],
            [0, 3, 2],
            [0, 4, 7],
            [0, 7, 3],
            [1, 2, 6],
            [1, 6, 5],
            [3, 7, 6],
            [3, 6, 2],
        ]
        yield "foundation", np.asarray([*points, *skirt]), np.asarray(faces)


def _draw_entrance_floor(meshes, front, a, axis, normal, bottom):
    if front.sill is None:
        for name, vertices, faces in entrance_steps(front, bottom):
            placed(meshes, name, vertices, faces, a, axis, normal, bottom)
    else:
        for section in front.floor:
            add_polygon_cap(meshes, "foundation", section.footprint, section.elevation)


def draw_low_front(
    meshes, a, b, bottom, top, wall, view, front, buried=None, *, footprint=None
):
    width, axis, normal = edge_frame(a, b)
    height = top - bottom
    distance = np.linalg.norm(a + axis * front.station - np.asarray(view.eye))
    detail = view.focal * WINDOW_RECESS_M >= RELIEF_PIXELS * max(1.0, distance)
    threshold = 0.0 if front.sill is None else front.sill - bottom
    door = door_opening(front.station, threshold)
    face = shapely.box(0, 0, width, height)
    clear = opening_area(face, buried, bottom)
    windows = [
        opening
        for opening in front_windows(width, height, front.station)
        if clear.covers(shapely.box(*opening))
    ]
    glazed = draw_window_rooms(
        meshes, windows if detail else (), a, axis, normal, bottom, height, footprint
    )
    entry_visible = front.sill is None or clear.covers(shapely.box(*door))
    openings = [(door, "entrance door")] if entry_visible else []
    openings.extend((x, "glass") for x in windows)
    for opening, material in openings:
        if material == "glass" and opening in glazed:
            material = WINDOW_GLAZING
        for name, vertices, faces in opening_parts(
            opening,
            material,
            detail,
            continuous_floor=material == "entrance door" and front.sill is not None,
        ):
            placed(meshes, name, vertices, faces, a, axis, normal, bottom)
    holes = [shapely.box(*opening) for opening, _ in openings]
    wall_parts = clipped_wall(face, holes)
    placed(meshes, wall, *wall_parts, a, axis, normal, bottom)
    if entry_visible:
        _draw_entrance_floor(meshes, front, a, axis, normal, bottom)


def street_openings(width, height, detail, entry, bottom):
    pitch = width / len(detail)
    stations = (np.arange(len(detail)) + 0.5) * pitch
    door = np.argmin(abs(stations - entry.station)) if entry else -1
    half_window = min(0.66, pitch * 0.27)
    for i, (u, lod) in enumerate(zip(stations, detail, strict=True)):
        if i == door:
            threshold = 0.0 if entry.sill is None else entry.sill - bottom
            yield door_opening(entry.station, threshold), "entrance door", lod == 2
        elif lod:
            yield (
                (u - half_window, 0.91, u + half_window, height - 0.72),
                "glass",
                lod == 2,
            )


def draw_street_storey(
    meshes,
    a,
    b,
    bottom,
    top,
    wall,
    view,
    exposed,
    entry,
    buried=None,
    *,
    footprint=None,
):
    if np.linalg.norm(b - a) < 0.01:
        return
    width, axis, normal = edge_frame(a, b)
    height = top - bottom
    face = (
        shapely.box(0, 0, width, height)
        if exposed is None
        else translate(exposed, yoff=-bottom)
    )
    if face.is_empty:
        return
    clear = opening_area(face, buried, bottom)
    columns = max(1, round(width / BAY_PITCH_M))
    detail = bay_detail(
        view,
        np.asarray(view.eye) - a,
        axis,
        normal,
        width / columns,
        columns,
        bottom,
        top,
    )
    if width <= 2.0:
        detail.fill(0)
    openings = [
        (opening, material, relief)
        for opening, material, relief in street_openings(
            width, height, detail, entry, bottom
        )
        if clear.covers(shapely.box(*opening))
    ]
    glazed = draw_window_rooms(
        meshes,
        (
            opening
            for opening, material, relief in openings
            if relief and material == "glass"
        ),
        a,
        axis,
        normal,
        bottom,
        height,
        footprint,
    )
    for opening, material, relief in openings:
        if material == "glass" and opening in glazed:
            material = WINDOW_GLAZING
        is_entry = material == "entrance door"
        for name, vertices, faces in opening_parts(
            opening,
            material,
            relief,
            continuous_floor=is_entry and entry.sill is not None,
        ):
            placed(meshes, name, vertices, faces, a, axis, normal, bottom)
        if is_entry:
            _draw_entrance_floor(meshes, entry, a, axis, normal, bottom)
    base = wall.replace("wall", "street base", 1)
    holes = [shapely.box(*opening) for opening, _, _ in openings]
    placed(meshes, base, *clipped_wall(face, holes), a, axis, normal, bottom)
    if (detail == 2).any():
        belt = shapely.LineString([(0, height - 0.20), (width, height - 0.20)])
        spans = [
            [part.bounds[0], part.bounds[2]]
            for part in shapely.get_parts(clear.intersection(belt))
            if part.length > 0.01
        ]
        if spans:
            trim = members(spans, [[height - 0.20, height - 0.06]], 0.001, 0.085)
            placed(meshes, "street trim", *trim, a, axis, normal, bottom)
