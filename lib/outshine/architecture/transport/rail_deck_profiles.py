"""Fit the longitudinal level of a rail deck on its mapped footprint."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import diags, vstack

from .rail_parameters import BALLAST_WIDTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE

PROFILE_SPACING_M = 4.0


@dataclass(frozen=True, slots=True)
class RailDeckProfile:
    origin: np.ndarray
    direction: np.ndarray
    stations: np.ndarray
    elevations: np.ndarray

    def height(self, xy):
        return np.interp(
            (np.asarray(xy) - self.origin) @ self.direction,
            self.stations,
            self.elevations,
        )

    def deck_breaks(self):
        return self.stations

    def strips(self, area):
        xy = shapely.get_coordinates(area) - self.origin
        cross = self.direction[::-1] * [-1, 1]
        lateral = xy @ cross
        stations = self.stations[:, None] * self.direction
        left, right = (
            stations + (lateral.min() - 1) * cross,
            stations + (lateral.max() + 1) * cross,
        )
        return shapely.polygons(
            np.stack((left[:-1], left[1:], right[1:], right[:-1]), axis=1) + self.origin
        )


def _requirements(profile, contacts, maximum):
    areas, clearance = zip(*contacts, strict=True)
    index = shapely.STRtree(areas)
    strips = profile.strips(shapely.union_all(areas))
    strip, contact = index.query(strips, "intersects")
    overlaps = shapely.intersection(strips[strip], index.geometries[contact])
    active = shapely.area(overlaps) > 1e-8
    floors = np.full(len(strips), -np.inf)
    values = [
        maximum(area) + clearance[i]
        for area, i in zip(overlaps[active], contact[active], strict=True)
    ]
    np.maximum.at(floors, strip[active], values)
    return floors


def fit_rail_deck_profile(group, footprint, contacts, maximum):
    longest = max(group, key=lambda track: track.length)
    origin, end = np.asarray(longest.coords)[[0, -1]]
    if np.linalg.norm(end - origin) <= BALLAST_WIDTH:
        return None
    direction = (end - origin) / np.linalg.norm(end - origin)
    coordinates = (shapely.get_coordinates(footprint) - origin) @ direction
    lo, hi = coordinates.min(), coordinates.max()
    stations = np.linspace(lo, hi, 1 + int(np.ceil((hi - lo) / PROFILE_SPACING_M)))
    count = len(stations)
    if count < 3:
        return None
    profile = RailDeckProfile(origin, direction, stations, np.empty(count))
    limits = _requirements(profile, contacts, maximum)
    floor = np.maximum(np.r_[-np.inf, limits], np.r_[limits, -np.inf])
    if not np.isfinite(floor).all():
        return None
    step = np.diff(stations)
    grade = diags((-1 / step, 1 / step), (0, 1), shape=(count - 1, count), format="csr")
    change = (grade[1:] - grade[:-1]).multiply((2 / (step[1:] + step[:-1]))[:, None])
    terminals = np.asarray([track.coords[i] for track in group for i in (0, -1)])
    ends = (terminals - origin) @ direction
    flat = (
        (stations[:-1, None] < ends + BALLAST_WIDTH / 2)
        & (stations[1:, None] > ends - BALLAST_WIDTH / 2)
    ).any(axis=1)
    limits = np.where(flat, 0, MAXIMUM_RAIL_GRADE)
    fit = linprog(
        np.ones(count),
        A_ub=vstack((grade, -grade, change, -change)).tocsr(),
        b_ub=np.r_[limits, limits, np.full(2 * (count - 2), MAXIMUM_GRADE_CHANGE)],
        bounds=list(zip(floor, [None] * count, strict=True)),
        method="highs",
        options={"time_limit": 2.0},
    )
    if not fit.success:
        return None
    return RailDeckProfile(origin, direction, stations, fit.x)


def clears_rail_deck_profile(profile, contacts, maximum):
    limit = _requirements(profile, contacts, maximum)
    return np.all(
        np.minimum(profile.elevations[:-1], profile.elevations[1:]) >= limit - 5e-6
    )
