"""Adjust a retained road deck in its longitudinal grade coordinates."""

from collections.abc import Sequence
from time import monotonic

import clarabel
import numpy as np
import shapely
from scipy.sparse import csc_matrix, diags, eye, vstack

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .deck_grades import RoadDeckCorrection, RoadDeckLift
from .heights import HeightBudget, solve_profile_heights
from .road_grade_contacts import APPROACH_SLOPE_SAMPLE_M, GRADE_CHANGE_PER_M


def _station_rows(points, stations):
    index = np.clip(np.searchsorted(stations, points) - 1, 0, len(stations) - 2)
    fraction = (points - stations[index]) / (stations[index + 1] - stations[index])
    row = np.arange(len(points))
    return csc_matrix(
        (np.r_[1 - fraction, fraction], (np.tile(row, 2), np.r_[index, index + 1])),
        shape=(len(points), len(stations)),
    )


def _fixed_stations(stations, station, contacts):
    fixed = np.zeros(len(stations), dtype=bool)
    fixed[[0, 1, -2, -1]] = True
    for contact in contacts:
        if contact.is_empty:
            continue
        limits = station(shapely.get_coordinates(contact))
        start = max(0, np.searchsorted(stations, limits.min(), side="right") - 1)
        end = min(len(stations), np.searchsorted(stations, limits.max()) + 1)
        fixed[start:end] = True
    return fixed


def _nominal_slopes(deck, stations):
    base = deck.deck_grade
    knots = stations if base is None else np.union1d(stations, base.gradient_breaks())
    points = deck.origin + knots[:, None] * deck.direction
    grades = np.array(
        [deck.surface_gradient(point) @ deck.direction for point in points]
    )
    slope = grades[np.searchsorted(knots, stations)]
    lower, upper = np.minimum(slope[1:], slope[:-1]), np.maximum(slope[1:], slope[:-1])
    interval = np.clip(np.searchsorted(stations, knots) - 1, 0, len(lower) - 1)
    np.minimum.at(lower, interval, grades)
    np.maximum.at(upper, interval, grades)
    return lower, upper


def fit_road_deck_clearance(
    deck,
    minimum: tuple[np.ndarray, np.ndarray],
    maximum_grade: float,
    *,
    maximum: tuple[np.ndarray, np.ndarray] | None = None,
    fixed_contacts: Sequence = (),
    deadline: float | None = None,
):
    base = deck.deck_grade
    if base is not None and (
        not isinstance(base, RoadDeckLift)
        or not np.array_equal(base.origin, deck.origin)
        or not np.array_equal(base.direction, deck.direction)
    ):
        return None
    points, lift = minimum
    if not len(points) or np.max(lift) <= 0 or maximum_grade <= abs(deck.cross_grade):
        return None

    def station(xy):
        return (xy - deck.origin) @ deck.direction

    outline = station(shapely.get_coordinates(deck.footprint))
    count = int(np.ceil(np.ptp(outline) / (APPROACH_SLOPE_SAMPLE_M / 2))) + 1
    budget = HeightBudget()
    if not 5 <= count <= budget.max_vertices:
        return None
    stations = np.linspace(outline.min(), outline.max(), count)
    spacing = stations[1] - stations[0]
    slope = (diags((-1.0, 1.0), (0, 1), shape=(count - 1, count)) / spacing).tocsc()
    bend = (
        diags((1.0, -2.0, 1.0), (0, 1, 2), shape=(count - 2, count)) / spacing**2
    ).tocsc()
    grade = np.sqrt(maximum_grade**2 - deck.cross_grade**2)
    least, most = _nominal_slopes(deck, stations)
    nominal = deck.height(deck.origin + stations[:, None] * deck.direction)
    curvature = bend @ nominal
    fixed = _fixed_stations(stations, station, fixed_contacts)
    identity = eye(count, format="csc")
    rows = [
        slope,
        -slope,
        bend,
        -bend,
        -identity,
        -_station_rows(station(points), stations),
    ]
    bounds = [
        grade - most,
        grade + least,
        GRADE_CHANGE_PER_M - curvature,
        GRADE_CHANGE_PER_M + curvature,
        np.zeros(count),
        -lift,
    ]
    if maximum is not None:
        xy, allowance = maximum
        rows.append(_station_rows(station(xy), stations))
        bounds.append(allowance)
    matrix = vstack(rows, format="csc")[:, ~fixed]
    bounds = np.concatenate(bounds)

    def valid(controls):
        return np.max(matrix @ controls - bounds) <= CONTACT_TOLERANCE_M

    initial = np.zeros(matrix.shape[1])
    if not len(initial):
        return None
    local_deadline = monotonic() + budget.time_limit_s
    if deadline is not None:
        local_deadline = min(deadline, local_deadline)
    adjustment = solve_profile_heights(
        matrix,
        bounds,
        [clarabel.NonnegativeConeT(len(bounds))],
        initial,
        valid,
        local_deadline,
        (eye(len(initial), format="csc"), initial),
    )
    if adjustment is None:
        return None
    offset = np.zeros(count)
    offset[~fixed] = adjustment
    return RoadDeckCorrection(deck.origin, deck.direction, stations, offset, base)
