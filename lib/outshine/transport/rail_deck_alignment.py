"""Fit a common horizontal continuation at a mapped rail deck end."""

from collections import defaultdict
from dataclasses import replace

import numpy as np
import shapely

from .elevated_rail import BALLAST_WIDTH
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_hardware import RailRecipe
from .rail_turnouts import MINIMUM_TURN_RADIUS_M, TURN_CHORD_ERROR_M

_RECIPE = RailRecipe()
_DIRECTION_TOLERANCE = RAIL_CONTACT_TOLERANCE_M / BALLAST_WIDTH


def _deck_departures(decks, terminal_modes):
    departures = defaultdict(list)
    for deck in decks:
        for track in deck.tracks:
            for endpoint, neighbour in ((0, 1), (-1, -2)):
                point = track.coords[endpoint]
                if deck.mode not in terminal_modes.get(point, ()):
                    continue
                tangent = np.subtract(point, track.coords[neighbour])
                tangent /= np.linalg.norm(tangent)
                options = departures[point]
                if all(
                    np.linalg.norm(tangent - other) > _DIRECTION_TOLERANCE
                    for other in options
                ):
                    options.append(tangent)
    return {
        point: options[0] for point, options in departures.items() if len(options) == 1
    }


def _approach_curve(start, heading, tangent, reach, allowance):
    nose = start + _RECIPE.sleeper_width_m * tangent
    target = start + reach * heading
    length = np.linalg.norm(target - nose)
    controls = np.asarray(
        (nose, nose + length / 3 * tangent, target - length / 3 * heading, target)
    )
    steps = np.diff(controls, axis=0)
    speed = 3 * (steps @ heading).min()
    acceleration = 6 * np.linalg.norm(np.diff(steps, axis=0), axis=1).max()
    offset = (controls - start) @ (heading[::-1] * [-1, 1])
    if (
        speed <= 0
        or acceleration * MINIMUM_TURN_RADIUS_M > speed**2
        or abs(offset).max() > allowance
    ):
        return None
    count = max(2, int(np.ceil(np.sqrt(acceleration / (8 * TURN_CHORD_ERROR_M)))))
    t = np.linspace(0, 1, count + 1)[:, None]
    u = 1 - t
    return (
        u**3 * controls[0]
        + 3 * u**2 * t * controls[1]
        + 3 * u * t**2 * controls[2]
        + t**3 * controls[3]
    )


def align_deck_terminals(layout, decks, terminal_modes, allowance):
    departures = _deck_departures(decks, terminal_modes)
    if not departures:
        return layout, frozenset()
    ends, limits = defaultdict(list), defaultdict(list)
    for axis in layout.axes:
        split = (
            len(axis.coords) == 2
            and axis.coords[0] in departures
            and axis.coords[-1] in departures
        )
        for side, neighbour in ((0, 1), (-1, -2)):
            point = axis.coords[side]
            if point in departures:
                arm = np.subtract(axis.coords[neighbour], point)
                ends[point].append(arm)
                limits[point].append(np.linalg.norm(arm) / (2 if split else 1))
    curves, aligned = {}, set()
    for point, arms in ends.items():
        lengths = np.linalg.norm(arms, axis=1)
        directions = np.asarray(arms) / lengths[:, None]
        heading, tangent = directions[0], departures[point]
        if np.linalg.norm(directions - heading, axis=1).max() > _DIRECTION_TOLERANCE:
            continue
        difference = np.linalg.norm(heading - tangent)
        if difference <= _DIRECTION_TOLERANCE:
            aligned.add(point)
            continue
        reach = max(
            3 * _RECIPE.sleeper_spacing_m, 6 * MINIMUM_TURN_RADIUS_M * difference
        )
        if reach >= min(limits[point]):
            continue
        curve = _approach_curve(np.asarray(point), heading, tangent, reach, allowance)
        if curve is not None:
            curves[point] = curve
            aligned.add(point)

    def align(axis):
        start, end = curves.get(axis.coords[0]), curves.get(axis.coords[-1])
        if start is None and end is None:
            return axis
        points = np.asarray(axis.coords)
        line = shapely.LineString(
            np.vstack(
                (
                    points[:1],
                    start if start is not None else points[:0],
                    points[1:-1],
                    end[::-1] if end is not None else points[:0],
                    points[-1:],
                )
            )
        )
        return line if line.is_simple else axis

    return replace(
        layout,
        ordinary=tuple(map(align, layout.ordinary)),
        turnouts=tuple(
            replace(turn, main=align(turn.main), branch=align(turn.branch))
            for turn in layout.turnouts
        ),
        diamonds=tuple(
            replace(diamond, axes=tuple(map(align, diamond.axes)))
            for diamond in layout.diamonds
        ),
    ), frozenset(aligned)
