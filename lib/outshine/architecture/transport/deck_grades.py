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

    def deck_breaks(self):
        start, low, high, end = self.stations
        bounds = (start, (start + low) / 2, low, high, (high + end) / 2, end)
        return np.unique(
            np.concatenate(
                [
                    np.linspace(a, b, int(np.ceil((b - a) / 2.0)) + 1)
                    for a, b in pairwise(bounds)
                ]
            )
        )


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
    points = []
    for start, end, s0, s1 in zip(
        xy[:-1], xy[1:], stations[:-1], stations[1:], strict=True
    ):
        points.append(start)
        between = breaks[(breaks > min(s0, s1)) & (breaks < max(s0, s1))]
        if len(between):
            if s1 < s0:
                between = between[::-1]
            points.extend(start + (between - s0)[:, None] * ((end - start) / (s1 - s0)))
    return np.asarray([*points, xy[-1]])
