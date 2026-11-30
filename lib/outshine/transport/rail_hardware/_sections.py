"""Sweep adjacent rail sections with shared frames and one sleeper phase."""

import numpy as np
import shapely

from ._build import DEFAULT_BUDGET, DEFAULT_RECIPE, rail_frame
from ._geometry import (
    SECTION,
    bake_rail_sleepers,
    footprints,
    sleeper_instances,
    sleeper_stations,
    sweep_rails,
)


def rail_hardware_sections(
    xy, support, *, vertex_limit, station_limit, recipe=DEFAULT_RECIPE
):
    frame, _ = rail_frame(xy, recipe)
    if frame is None:
        return
    lengths, miter, _ = frame
    stations = np.r_[0.0, np.cumsum(lengths)]
    if stations[-1] < recipe.sleeper_width_m:
        return
    wanted = sleeper_stations(
        stations[-1], recipe.sleeper_spacing_m, recipe.sleeper_width_m
    )
    size = recipe.sleeper_length_m, recipe.sleeper_width_m, recipe.sleeper_height_m
    transforms = sleeper_instances(xy, stations, wanted, size, 0.0)
    shapes, keep, _ = footprints(xy, miter, recipe.gauge_m, transforms)
    if shapes is None or not shapely.covers(support, shapes).all():
        return
    transforms, wanted = transforms[keep], wanted[keep]
    ring_vertices = 2 * len(SECTION)
    station_limit = min(
        station_limit,
        DEFAULT_BUDGET.maximum_stations,
        DEFAULT_BUDGET.maximum_rail_vertices // ring_vertices,
        vertex_limit // ring_vertices,
    )
    sleeper_limit = min(DEFAULT_BUDGET.maximum_sleepers, vertex_limit // 8)
    end = len(stations) - 1
    first = 0
    while first < end:
        left = np.searchsorted(wanted, stations[first])
        last = min(first + station_limit - 1, end)
        if left + sleeper_limit < len(wanted):
            limit = (
                np.searchsorted(stations, wanted[left + sleeper_limit], side="right")
                - 1
            )
            last = min(last, limit)
        if last <= first:
            return
        right = np.searchsorted(wanted, stations[last])
        rows = slice(first, last + 1)
        rails = sweep_rails(
            xy[rows],
            miter[rows],
            0.0,
            recipe.gauge_m,
            recipe.sleeper_height_m,
            caps=(first == 0, last == end),
        )
        yield first, last, rails, bake_rail_sleepers(transforms[left:right])
        first = last
