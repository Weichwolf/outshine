"""Fit horizontal and vertical continuations at mapped rail deck ends."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M

from .rail_hardware import RailRecipe
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_CONTACT_TOLERANCE_M,
)
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    MINIMUM_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
)
from .rail_vehicle import CAR_LENGTH_M, passenger_clearance

_RECIPE = RailRecipe()
_DIRECTION_TOLERANCE = RAIL_CONTACT_TOLERANCE_M / BALLAST_WIDTH


def terminal_modes_for(courses):
    modes = defaultdict(set)
    for nodes, axis in courses:
        for end in (0, -1):
            if nodes[end].cut is None:
                modes[axis.coords[end]].add(nodes[end].domain[0])
    return modes


def _deck_departures(decks, terminal_modes):
    departures = defaultdict(list)
    for deck in decks:
        switch = getattr(deck, "shared_tip_switch", None)
        if switch is not None:
            main = switch[0].layout.turnouts[0].main
        for track in deck.tracks:
            for endpoint, neighbour in ((0, 1), (-1, -2)):
                point = track.coords[endpoint]
                if deck.mode not in terminal_modes.get(point, ()):
                    continue
                if switch is not None and point == main.coords[0]:
                    tangent = np.subtract(point, main.coords[1])
                else:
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
    # The last two controls lie on the original axis. Check the actual
    # lateral extremum of (1-t)^2 ((1-t)a + 3tb), not its control hull.
    a, b = abs(offset[:2])
    t = (b - a) / (3 * b - a) if b > a else 0.0
    excursion = (1 - t) ** 2 * ((1 - t) * a + 3 * t * b)
    if (
        speed <= 0
        or acceleration * MINIMUM_TURN_RADIUS_M > speed**2
        or excursion > allowance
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


def _short_approach(start, heading, tangent, limit, allowance):
    """Return to the original line with two opposite arcs of equal radius."""
    radius = MINIMUM_TURN_RADIUS_M
    nose = _RECIPE.sleeper_width_m / 2
    normal = heading[::-1] * [-1, 1]
    angle = np.arctan2(tangent @ normal, tangent @ heading)
    normal *= np.sign(angle)
    angle = abs(angle)
    offset = nose * np.sin(angle) + radius * (1 - np.cos(angle))
    if angle >= np.pi / 2 or offset > allowance:
        return None
    # Both arcs must absorb half the peak lateral offset after the first tangent.
    reverse = np.arccos(1 - offset / (2 * radius))
    reach = nose * np.cos(angle) + radius * (np.sin(angle) + 2 * np.sin(reverse))
    if reach >= limit:
        return None
    step = 2 * np.arccos(1 - TURN_CHORD_ERROR_M / radius)
    points = [start + nose * tangent]
    for a, b in ((angle, -reverse), (-reverse, 0)):
        count = max(1, int(np.ceil(abs(b - a) / step)))
        angles = np.linspace(a, b, count + 1)[1:]
        delta = np.outer(np.sin(angles) - np.sin(a), heading) + np.outer(
            np.cos(a) - np.cos(angles), normal
        )
        points.extend(points[-1] + np.sign(b - a) * radius * delta)
    return np.asarray(points)


def deck_car_clearance(parts, fitted, decks):
    """Protect through cars from the end walls of recovered neighbouring beds."""
    if not parts or not decks or not fitted:
        return shapely.Polygon()
    ports = defaultdict(list)
    for deck in decks:
        for track in deck.tracks:
            ports[track.coords[0]].append(track)
            ports[track.coords[-1]].append(track.reverse())
    half = BALLAST_WIDTH / 2
    area = shapely.union_all(
        shapely.buffer(parts, half, cap_style="flat", join_style="mitre")
    )
    paths = []
    for line in fitted:
        for end in (0, -1):
            for track in ports.get(line.coords[end], ()):
                lead = line if end == -1 else line.reverse()
                approach = substring(lead, -CAR_LENGTH_M, lead.length)
                if not approach.dwithin(area, CAR_LENGTH_M / 2):
                    continue
                span = substring(track, 0, CAR_LENGTH_M)
                path = shapely.LineString([*approach.coords, *list(span.coords)[1:]])
                paths.extend((path, path.reverse()))
    return passenger_clearance(area, paths, step=0.25)


def _ramp_allowance(width):
    return (width - _RECIPE.sleeper_length_m) / 2


def align_deck_terminals(layout, decks, terminal_modes, *, width=BALLAST_WIDTH):
    allowance = _ramp_allowance(width)
    departures = _deck_departures(decks, terminal_modes)
    if not departures:
        return layout, frozenset()
    # Competing ordinary routes are alternatives until bed fitting picks one.
    # All arms must be able to meet the same deck tangent and elevation.
    ends = defaultdict(list)
    for axis in layout.axes:
        split = (
            len(axis.coords) == 2
            and axis.coords[0] in departures
            and axis.coords[-1] in departures
        )
        for side, neighbour in ((0, 1), (-1, -2)):
            point = axis.coords[side]
            if point in departures:
                ends[point].append((axis.coords[neighbour], split))
    curves, aligned = {}, set()
    for point, arms in ends.items():
        tangent = departures[point]
        neighbours, splits = zip(*arms, strict=True)
        vectors = np.subtract(neighbours, point)
        lengths = np.linalg.norm(vectors, axis=1)
        if not lengths.all():
            continue
        headings = vectors / lengths[:, None]
        limits = lengths / np.where(splits, 2, 1)
        # A turnout shares its stem until the first arm bends away.
        if (
            len(arms) > 1
            and np.linalg.norm(headings - headings[0], axis=1).max()
            <= _DIRECTION_TOLERANCE
        ):
            headings[:] = headings[limits.argmin()]
            limits[:] = limits.min()
        candidates = {}
        for neighbour, heading, limit in zip(neighbours, headings, limits, strict=True):
            difference = np.linalg.norm(heading - tangent)
            if difference <= _DIRECTION_TOLERANCE:
                continue
            reach = max(
                3 * _RECIPE.sleeper_spacing_m, 6 * MINIMUM_TURN_RADIUS_M * difference
            )
            if reach < limit:
                curve = _approach_curve(
                    np.asarray(point), heading, tangent, reach, allowance
                )
            else:
                curve = _short_approach(
                    np.asarray(point), heading, tangent, limit, allowance
                )
            if curve is None:
                break
            candidates[point, neighbour] = curve
        else:
            curves.update(candidates)
            aligned.add(point)

    def align(axis):
        if not curves:
            return axis
        start = curves.get((axis.coords[0], axis.coords[1]))
        end = curves.get((axis.coords[-1], axis.coords[-2]))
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


@dataclass(frozen=True, slots=True)
class RailTerminal:
    elevation: float
    outgoing_grade: float = 0.0


def approach_contacts(lines, approaches):
    """Start the remaining surface track at the far end of each fitted ramp."""
    ramps = {track.coords[end]: bed for (track, end), bed in approaches.items()}
    contacts = {}
    remaining = []
    for line in lines:
        for end in (0, -1):
            bed = ramps.get(line.coords[end])
            if bed is None:
                continue
            axis = shapely.LineString(bed.centreline)
            if axis.coords[-1] == line.coords[end]:
                axis = axis.reverse()
            point = shapely.Point(axis.coords[-1])
            if not line.dwithin(point, RAIL_CONTACT_TOLERANCE_M):
                continue
            station = line.project(point)
            start, stop = (0, line.length) if end == 0 else (line.length, 0)
            if abs(stop - station) <= RAIL_CONTACT_TOLERANCE_M:
                continue
            if axis.hausdorff_distance(
                substring(line, start, station)
            ) > _ramp_allowance(BALLAST_WIDTH):
                continue
            tip = np.asarray(axis.coords[-2:])
            run = np.linalg.norm(tip[1] - tip[0])
            z = bed.surface.partition_heights(tip)
            if run <= RAIL_CONTACT_TOLERANCE_M or not np.isfinite(z).all():
                continue
            line = (
                substring(line, station, stop)
                if end == 0
                else substring(line, stop, station)
            )
            contacts[line.coords[end]] = RailTerminal(z[1], (z[1] - z[0]) / run)
        remaining.append(line)
    return tuple(remaining), contacts


# The inner ballast edge runs a shorter distance through a bend.
APPROACH_GRADE = MAXIMUM_RAIL_GRADE * (1 - BALLAST_WIDTH / (2 * MINIMUM_TURN_RADIUS_M))


def approach_rise(distance):
    run = np.maximum(0, distance - PROFILE_SPACING_M)
    ramp = np.minimum(run, APPROACH_GRADE / MAXIMUM_GRADE_CHANGE)
    return 0.5 * MAXIMUM_GRADE_CHANGE * ramp**2 + APPROACH_GRADE * (run - ramp)


def deck_approach_height(height, lines, terminals, *, terminal_height=None):
    if not terminals:
        return height
    grade = APPROACH_GRADE
    # Propagate deck levels through short legs before fitting individual beds.
    links = defaultdict(list)
    for line in lines:
        for end in (0, -1):
            links[line.coords[end]].append(line)
    terminal_height = terminal_height or height
    supports = []
    for point, terminal in terminals.items():
        level = terminal.elevation
        reach = (level - BALLAST_DEPTH - terminal_height(np.array([point]))[0]) / grade
        if not np.isfinite(reach) or reach <= 0:
            continue
        reach += PROFILE_SPACING_M + grade / MAXIMUM_GRADE_CHANGE
        origin = shapely.Point(point)
        pending = [point]
        connected = set()
        while pending:
            node = pending.pop()
            for line in links[node]:
                if line in connected:
                    continue
                connected.add(line)
                for end in (0, -1):
                    other = line.coords[end]
                    if other != node and origin.dwithin(shapely.Point(other), reach):
                        pending.append(other)
        if connected:
            area = shapely.MultiLineString(
                sorted(connected, key=lambda line: line.wkb)
            ).buffer(BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M)
            shapely.prepare(area)
            supports.append((np.asarray(point), level - BALLAST_DEPTH, area))

    def prior(xy):
        z = np.array(height(xy), dtype=float, copy=True)
        for origin, level, area in supports:
            selected = shapely.intersects_xy(area, *xy.T)
            if not selected.any():
                continue
            fall = approach_rise(np.linalg.norm(xy[selected] - origin, axis=1))
            z[selected] = np.maximum(z[selected], level - fall)
        return z

    return prior if supports else height
