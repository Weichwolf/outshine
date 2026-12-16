"""Fit a straight station stair with level end treads and intermediate rests."""

import numpy as np
import shapely

from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    fit_stairway_with_rest,
    stairway_from_treads,
)

from .platform_underpass import WALK_WIDTH_M

END_RESERVE_M = 0.28


def station_flight(path, floor, top):
    ends = np.array(path.coords)
    direction = (ends[1] - ends[0]) / path.length
    # Reserve part of each horizontal end tread before distributing
    # the rise. Restore that length afterwards for the walking sweep.
    inner = ends + np.outer([END_RESERVE_M, -END_RESERVE_M], direction)
    stair = fit_stairway_with_rest(
        shapely.LineString(inner),
        WALK_WIDTH_M,
        floor,
        top,
        "station terrazzo",
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if stair is None:
        return
    strips = stair.sections.copy()
    strips[0] -= END_RESERVE_M * direction
    strips[-1] += END_RESERVE_M * direction
    return stairway_from_treads(
        ends,
        np.concatenate([strips[:-1], strips[1:, ::-1]], axis=1),
        stair.heights,
        stair.material,
    )
