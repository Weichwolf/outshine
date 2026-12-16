"""Fit habitable lower storeys and daylight openings to retained foundations."""

import itertools
from dataclasses import replace

import numpy as np
import shapely

from outshine.materials.glazing import WINDOW_GLAZING

from .building_envelope import exposed_wall
from .building_foundations import SINK_M
from .entrances import APPROACH_WIDTH_M, STREET_STOREY_M, edge_frame
from .facade import bay_detail
from .facade_geometry import clipped_wall, placed, wall_panel
from .facade_layout import (
    BAY_PITCH_M,
    MIN_WINDOW_WALL_M,
    SILL_MARGIN_M,
    WindowProportions,
)
from .facade_openings import draw_window_sill, opening_parts
from .interiors.window_views import draw_window_rooms, room_clearance


def fit_hillside_storeys(form, ground):
    """Use exposed retained volume when a complete downhill bay clears grade."""
    pad = form.foundation
    if (
        ground is None
        or pad is None
        or pad.apron_m
        or form.minimum_height
        or form.passages
        or form.station is not None
        or form.bottom - pad.sole_m < STREET_STOREY_M
    ):
        return form
    corners = np.asarray(form.polygon.exterior.coords)
    level = form.bottom
    for a, b in itertools.pairwise(corners):
        count = int(np.linalg.norm(b - a) / BAY_PITCH_M)
        if not count:
            continue
        edge = shapely.LineString([a, b])
        if ground.minimum(edge) > level - STREET_STOREY_M:
            continue
        for start, end in itertools.pairwise(np.linspace(a, b, count + 1)):
            grade = ground.height_range(shapely.LineString([start, end]))
            if grade is None:
                continue
            floor = max(grade[1], pad.sole_m + SINK_M)
            levels = int((form.bottom - floor) / STREET_STOREY_M)
            level = min(level, form.bottom - levels * STREET_STOREY_M)
    return form if level == form.bottom else replace(form, bottom=level, soffit=level)


BASEMENT_BAND_M = 2.6
BASEMENT_HEIGHTS_M = (1.35, 0.90, 0.45)
BASEMENT_WINDOWS = WindowProportions(0.42, BASEMENT_HEIGHTS_M[-1] / BASEMENT_BAND_M)
HEAD_DEPTH_M = 0.32
SPLASH_GAP_M = 0.15


def _daylight_openings(width, top, detail, clear):
    pitch = width / len(detail)
    half = pitch * BASEMENT_WINDOWS.width / 2
    head = top - HEAD_DEPTH_M
    for column in np.flatnonzero(detail):
        centre = (column + 0.5) * pitch
        left, right = centre - half, centre + half
        for height in BASEMENT_HEIGHTS_M:
            sill = head - height
            seat = shapely.box(
                left - SILL_MARGIN_M,
                sill - SILL_MARGIN_M - SPLASH_GAP_M,
                right + SILL_MARGIN_M,
                head,
            )
            if clear.covers(seat):
                yield (left, sill, right, head), detail[column] == 2
                break


def _daylight_area(a, b, width, sole, top, ground, face, entry):
    if ground is None or width <= MIN_WINDOW_WALL_M:
        return None
    edge = shapely.LineString([a, b])
    minimum_drop = HEAD_DEPTH_M + BASEMENT_HEIGHTS_M[-1] + SILL_MARGIN_M + SPLASH_GAP_M
    if ground.minimum(edge) >= top - minimum_drop or ground.height_range(edge) is None:
        return None
    clear = shapely.box(0, sole, width, top) if face is None else face
    buried = ground.buried(a, b, top - BASEMENT_BAND_M, top)
    if buried is not None:
        clear = clear.difference(buried)
    if entry is not None and entry.stairs is not None:
        half = APPROACH_WIDTH_M / 2
        clear = clear.difference(
            shapely.box(entry.station - half, sole, entry.station + half, top)
        )
    return clear


def draw_retained_wall(
    meshes,
    a,
    b,
    sole,
    top,
    view,
    neighbours,
    wall,
    ground,
    *,
    entry=None,
    footprint=None,
    excavations=None,
):
    if top <= sole or np.linalg.norm(b - a) < 0.01:
        return ()
    face = exposed_wall(a, b, sole, top, neighbours)
    if face is not None and face.is_empty:
        return ()
    width, axis, normal = edge_frame(a, b)
    clear = _daylight_area(a, b, width, sole, top, ground, face, entry)
    holes = []
    if clear is not None and not clear.is_empty:
        columns = max(1, round(width / BAY_PITCH_M))
        detail, _ = bay_detail(
            view,
            np.asarray(view.eye) - a,
            axis,
            normal,
            width / columns,
            columns,
            top - BASEMENT_BAND_M,
            top,
            BASEMENT_WINDOWS,
        )
        openings = list(_daylight_openings(width, top, detail, clear))
        floor = top - BASEMENT_BAND_M
        local = {
            opening: (opening[0], opening[1] - floor, opening[2], opening[3] - floor)
            for opening, relief in openings
            if relief
        }
        glazed = ()
        if (
            local
            and footprint is not None
            and excavations is not None
            and (np.asarray(view.eye) - a) @ normal > 0
        ):
            glazed = draw_window_rooms(
                meshes,
                local.values(),
                a,
                axis,
                normal,
                floor,
                BASEMENT_BAND_M,
                footprint,
                clearance=room_clearance(footprint, a, b),
                storey=-1,
                family=BASEMENT_WINDOWS,
                excavations=excavations,
            )
        for opening, relief in openings:
            holes.append(shapely.box(*opening))
            glass = WINDOW_GLAZING if local.get(opening) in glazed else "glass"
            for material, vertices, faces in opening_parts(opening, glass, relief):
                placed(meshes, material, vertices, faces, a, axis, normal, 0)
            if relief:
                draw_window_sill(meshes, opening, clear, a, axis, normal, 0)
    if face is None:
        if not holes:
            wall_panel(meshes, a, b, sole, top, wall)
            return ()
        face = shapely.box(0, sole, width, top)
    placed(meshes, wall, *clipped_wall(face, holes), a, axis, normal, 0)
    return tuple(hole.bounds for hole in holes)
