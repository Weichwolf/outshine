"""Fit habitable lower storeys and daylight openings to retained foundations."""

import itertools
from dataclasses import replace

import numpy as np
import shapely

from .building_envelope import exposed_wall
from .building_foundations import SINK_M
from .entrances import APPROACH_WIDTH_M, STREET_STOREY_M
from .facade import BAY_PITCH_M, WindowProportions, draw_facade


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
BASEMENT_WINDOWS = WindowProportions(0.42, 0.24)


def draw_retained_wall(
    meshes, a, b, sole, top, view, neighbours, wall, ground, *, entry=None
):
    band = top - BASEMENT_BAND_M
    sill = top - BASEMENT_BAND_M * (1 + BASEMENT_WINDOWS.height) / 2
    if ground is not None and np.linalg.norm(b - a) > 2:
        edge = shapely.LineString([a, b])
        if ground.minimum(edge) < sill and ground.height_range(edge) is not None:
            buried = ground.buried(a, b, band, top)
            if entry is not None and entry.stairs is not None:
                half = APPROACH_WIDTH_M / 2
                stair = shapely.box(
                    entry.station - half, band, entry.station + half, top
                )
                buried = stair if buried is None else buried.union(stair)
            draw_facade(
                meshes,
                a,
                b,
                band,
                top,
                view,
                grounded=False,
                bays=True,
                wall=wall,
                exposed=exposed_wall(a, b, band, top, neighbours),
                buried=buried,
                windows=BASEMENT_WINDOWS,
            )
            top = band
    if top > sole:
        draw_facade(
            meshes,
            a,
            b,
            sole,
            top,
            view,
            grounded=False,
            bays=False,
            wall=wall,
            exposed=exposed_wall(a, b, sole, top, neighbours),
        )
