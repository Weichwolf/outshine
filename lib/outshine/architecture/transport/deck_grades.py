"""Apply a geographically anchored vertical transition to a fitted deck."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np

from .rail_parameters import MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .road_grade_contacts import GRADE_CHANGE_PER_M


@dataclass(frozen=True, slots=True)
class DeckGradeControl:
    start: tuple
    end: tuple
    transition: float
    navigation_soffit: float | None


def deck_grade_control(record):
    start = np.asarray(record["start_lon_lat"], dtype=float)
    end = np.asarray(record["end_lon_lat_elevation_m"], dtype=float)
    transition = float(record["transition_m"])
    soffit = record.get("minimum_soffit_elevation_m")
    soffit = None if soffit is None else float(soffit)
    if (
        start.shape != (2,)
        or end.shape != (3,)
        or not np.isfinite(start).all()
        or not np.isfinite(end).all()
        or np.any(abs(np.vstack((start, end[:2]))) > [180, 90])
        or np.array_equal(start, end[:2])
        or not np.isfinite(transition)
        or transition <= 0
        or (soffit is not None and not np.isfinite(soffit))
    ):
        raise ValueError(
            "Deck grade needs geographic endpoints and a positive transition"
        )
    return DeckGradeControl(tuple(start), tuple(end), transition, soffit)


@dataclass(frozen=True, slots=True)
class DeckGrade:
    origin: np.ndarray
    direction: np.ndarray
    transition: float
    rate: float
    navigation_soffit: float | None

    def height(self, points):
        station = (points - self.origin) @ self.direction
        start = np.clip(station, 0, self.transition)
        return self.rate * (
            start**2 / (2 * self.transition) + np.maximum(0, station - self.transition)
        )

    def gradient_at(self, point):
        station = (point - self.origin) @ self.direction
        return self.direction * (self.rate * np.clip(station / self.transition, 0, 1))

    def deck_breaks(self):
        return np.linspace(0, self.transition, int(np.ceil(self.transition / 4.0)) + 1)

    def navigation_minimum(self, points, original):
        if self.navigation_soffit is None:
            return original
        return np.where(
            (points - self.origin) @ self.direction > 0.0,
            self.navigation_soffit,
            original,
        )


@dataclass(frozen=True, slots=True)
class RoadDeckLift:
    origin: np.ndarray
    direction: np.ndarray
    stations: tuple[float, float, float, float]
    rise: float

    def _transitions(self, points):
        start, low, high, end = self.stations
        station = (points - self.origin) @ self.direction
        return (
            np.clip((station - start) / (low - start), 0, 1),
            np.clip((station - high) / (end - high), 0, 1),
        )

    def height(self, points):
        up, down = self._transitions(points)

        def raise_at(fraction):
            return np.where(
                fraction <= 0.5, 2 * fraction**2, 1 - 2 * (1 - fraction) ** 2
            )

        return self.rise * (raise_at(up) - raise_at(down))

    def gradient_at(self, point):
        up, down = self._transitions(point)
        start, low, high, end = self.stations
        slope = (
            4
            * self.rise
            * (min(up, 1 - up) / (low - start) - min(down, 1 - down) / (end - high))
        )
        return self.direction * slope

    def gradient_breaks(self):
        start, low, high, end = self.stations
        return start, (start + low) / 2, low, high, (high + end) / 2, end

    def deck_breaks(self):
        return np.unique(
            np.concatenate(
                [
                    np.linspace(a, b, int(np.ceil((b - a) / 2.0)) + 1)
                    for a, b in pairwise(self.gradient_breaks())
                ]
            )
        )


@dataclass(frozen=True, slots=True)
class RoadDeckCorrection:
    origin: np.ndarray
    direction: np.ndarray
    stations: np.ndarray
    offsets: np.ndarray
    base: RoadDeckLift | None

    def height(self, points):
        station = (points - self.origin) @ self.direction
        correction = np.interp(station, self.stations, self.offsets, left=0, right=0)
        return (
            correction if self.base is None else self.base.height(points) + correction
        )

    def gradient_at(self, point):
        station = (point - self.origin) @ self.direction
        index = np.searchsorted(self.stations, station, side="right") - 1
        gradient = np.zeros(2) if self.base is None else self.base.gradient_at(point)
        if 0 <= index < len(self.stations) - 1:
            gradient += self.direction * (
                (self.offsets[index + 1] - self.offsets[index])
                / (self.stations[index + 1] - self.stations[index])
            )
        return gradient

    def deck_breaks(self):
        if self.base is None:
            return self.stations
        return np.union1d(self.stations, self.base.deck_breaks())


@dataclass(frozen=True, slots=True)
class TerminalDeckGrade:
    origin: np.ndarray
    direction: np.ndarray
    reach: float
    lift: float
    gradient_change: np.ndarray

    def _terms(self, points):
        offset = points - self.origin
        station = offset @ self.direction
        fraction = np.clip(1 + station / self.reach, 0, 1)
        lateral = offset - np.expand_dims(station, -1) * self.direction
        height_change = self.lift + lateral @ self.gradient_change
        slope_change = self.gradient_change @ self.direction
        return station, fraction, height_change, slope_change

    def height(self, points):
        station, fraction, height_change, slope_change = self._terms(points)
        return (
            fraction**2 * (3 - 2 * fraction) * height_change
            + fraction**2 * (fraction - 1) * self.reach * slope_change
            + np.maximum(station, 0) * slope_change
        )

    def gradient_at(self, point):
        _, fraction, height_change, slope_change = self._terms(point)
        profile = fraction**2 * (3 - 2 * fraction)
        along = (
            6 * fraction * (1 - fraction) * height_change / self.reach
            + (3 * fraction**2 - 2 * fraction) * slope_change
        )
        return (
            self.direction * (along - profile * slope_change)
            + profile * self.gradient_change
        )

    def deck_breaks(self):
        return np.linspace(-self.reach, 0, int(np.ceil(self.reach / 2)) + 1)


def terminal_deck_grade(origin, direction, before, after, lift, reach, sides, limit):
    normal = direction[::-1] * [-1, 1]
    change = after - before
    heights = lift + np.asarray(sides) * (change @ normal)
    rate = change @ direction
    if heights.min() < 0 or reach * rate > 3 * heights.min():
        return None
    quadratic = 3 * rate - 6 * heights / reach
    linear = 6 * heights / reach - 2 * rate
    extrema = np.clip(-linear / np.where(quadratic != 0, 2 * quadratic, 1), 0, 1)
    samples = np.vstack([np.zeros(2), np.ones(2), extrema])
    along = np.max(abs(before @ direction + samples * (quadratic * samples + linear)))
    cross = max(abs(before @ normal), abs(after @ normal))
    curvature = np.max(abs(np.r_[linear, 2 * quadratic + linear])) / reach
    if np.hypot(along, cross) > limit or curvature > GRADE_CHANGE_PER_M:
        return None
    return TerminalDeckGrade(origin, direction, reach, lift, change)


def fit_road_deck_lift(
    origin, direction, gradient, extent, plateau, rise, maximum_grade
):
    if not np.isfinite([*extent, *plateau, rise, maximum_grade]).all():
        return None
    low, high = plateau
    if rise <= 0 or maximum_grade <= 0 or not extent[0] < low <= high < extent[1]:
        return None
    along = gradient @ direction
    cross = gradient @ (direction[::-1] * [-1, 1])
    if np.linalg.norm(gradient) >= maximum_grade:
        return None
    available = np.sqrt(maximum_grade**2 - cross**2)
    curvature_run = np.sqrt(4 * rise / GRADE_CHANGE_PER_M)
    start = low - max(2 * rise / (available - along), curvature_run)
    end = high + max(2 * rise / (available + along), curvature_run)
    if start < extent[0] or end > extent[1]:
        return None
    return RoadDeckLift(origin, direction, (start, low, high, end), rise)


def fit_deck_grade(control, project, datum, plane):
    if plane is None:
        raise ValueError("Deck grade transition requires an anchored base plane")
    start, end = project(*np.array([control.start, control.end[:2]]).T)
    travel = end - start
    run = np.linalg.norm(travel)
    if not np.isfinite(run) or run <= control.transition:
        raise ValueError("Deck grade transition must fit within its endpoints")
    intercept, gradient = plane
    rate = (control.end[2] - datum - intercept - end @ gradient) / (
        run - control.transition / 2
    )
    direction = travel / run
    if (
        np.linalg.norm(gradient + rate * direction) > MAXIMUM_RAIL_GRADE
        or abs(rate) / control.transition > MAXIMUM_GRADE_CHANGE
    ):
        raise ValueError(
            "Deck profile exceeds the rail grade or vertical curvature limit"
        )
    soffit = control.navigation_soffit
    return DeckGrade(
        start,
        direction,
        control.transition,
        rate,
        None if soffit is None else soffit - datum,
    )


def section_deck_edge(xy, span):
    if span is None:
        return xy
    stations = (xy - span.origin) @ span.direction
    breaks = span.deck_breaks()
    # Projection and interpolation can round the same joint to opposite sides.
    tolerance = (
        8
        * np.finfo(float).eps
        * max(1.0, np.max(np.abs(xy)), np.max(np.abs(span.origin)))
    )
    points = []
    for start, end, s0, s1 in zip(
        xy[:-1], xy[1:], stations[:-1], stations[1:], strict=True
    ):
        points.append(start)
        between = breaks[
            (breaks > min(s0, s1) + tolerance) & (breaks < max(s0, s1) - tolerance)
        ]
        if len(between):
            if s1 < s0:
                between = between[::-1]
            points.extend(start + (between - s0)[:, None] * ((end - start) / (s1 - s0)))
    return np.asarray([*points, xy[-1]])
