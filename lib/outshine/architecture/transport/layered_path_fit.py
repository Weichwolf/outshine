"""Seat a layered path on the emitted pavement at its two approaches."""

from dataclasses import dataclass
from itertools import product
from math import ceil

import numpy as np
import shapely
from scipy.interpolate import CubicHermiteSpline
from shapely.ops import substring

from .bridge_passages import PassageRoute, route_sections
from .road_grade_contacts import pavement_edge_profile, surface_index

SEAT_STEP_M = 1.0
SEAT_REACH_M = 8.0
ALIGNMENT_TRANSITION_M = 12.0
ALIGNMENT_SAMPLE_M = 2.0


@dataclass(frozen=True, slots=True)
class SeatedPathRoute:
    route: PassageRoute
    edge_profiles: tuple[shapely.LineString, shapely.LineString]
    setbacks_m: tuple[float, float]


def _orientation(axis, at):
    lo, point, hi = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [at - 0.05, at, at + 0.05])
    )
    direction = hi - lo
    return point, direction / np.linalg.norm(direction)


def _join_axis(approach, at, corridor, join):
    start, into_host = _orientation(approach, at)
    end, out_of_join = _orientation(corridor, join)
    length = np.linalg.norm(end - start)
    if length < 0.1:
        return None
    profile = CubicHermiteSpline([0.0, length], [start, end], [-into_host, out_of_join])
    return profile(np.linspace(0, length, 1 + ceil(length / ALIGNMENT_SAMPLE_M)))


def _seat_distances(axis):
    return np.arange(
        SEAT_STEP_M, min(axis.length - 0.05, SEAT_REACH_M + 0.01), SEAT_STEP_M
    )


def seat_layered_path(route, bridge_surface, ground_surface, extent, *, width_m):
    centre = route.axis
    reach = min(ALIGNMENT_TRANSITION_M, centre.length / 4)
    middle = substring(centre, reach, centre.length - reach)
    bridge, ground = route.bridge.axis, route.ground.axis
    surfaces = (bridge_surface, ground_surface)
    indices = tuple(map(surface_index, surfaces))
    setbacks = product(_seat_distances(bridge), _seat_distances(ground))
    for left, right in sorted(setbacks, key=lambda pair: (sum(pair), pair)):
        start = _join_axis(bridge, left, centre, reach)
        end = _join_axis(ground, right, centre.reverse(), reach)
        if start is None or end is None:
            continue
        line = shapely.LineString(
            np.vstack((start[:-1], np.asarray(middle.coords), end[-2::-1]))
        )
        if not line.is_simple:
            continue
        layout = route_sections(line, width_m, spread_miters=True)
        if layout is None:
            continue
        station, sections, _, footprint = layout
        if not extent.covers(footprint):
            continue
        profiles = tuple(
            pavement_edge_profile(surface, index, shapely.LineString(section))
            for surface, index, section in zip(
                surfaces, indices, sections[[0, -1]], strict=True
            )
        )
        if all(profile is not None for profile in profiles):
            yield SeatedPathRoute(
                PassageRoute(
                    line,
                    station,
                    sections,
                    footprint,
                    (),
                    np.full(len(station), -np.inf),
                    route.material,
                    (),
                    route.source.attributes.domain[1],
                ),
                profiles,
                (float(left), float(right)),
            )
