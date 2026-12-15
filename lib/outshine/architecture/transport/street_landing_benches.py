"""Fit a through street across a landing while keeping the entrance edge fixed."""

from itertools import chain

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import route_area

from .bridge_junctions import BridgeJunction
from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .landing_junction import crossing_turns, junction_fit, turning_pads
from .road_grades import SHOULDER_GRADE
from .road_landing_grades import WalkGrade, fit_ground_profile, smooth_landing_shoulders

# Component limit for a constrained cut after ordinary shoulders fail.
CUT_BANK_GRADE = 1.2
THROUGH_COSINE = 0.98


def _continues(a, b):
    return a @ b > THROUGH_COSINE * np.linalg.norm(a) * np.linalg.norm(b)


def _through_course(axis, width, axes):
    # Carry the grade through a source split only on an unambiguous,
    # near-straight continuation of the same width.
    coords = list(axis.coords)
    for end in (0, -1):
        tip = coords[end]
        forward = np.subtract(tip, coords[1 if end == 0 else -2])
        choices = set()
        for other, span, _, _ in axes:
            if span != width or other == axis:
                continue
            if other.coords[0] == tip:
                points = other.coords[:]
            elif other.coords[-1] == tip:
                points = other.coords[::-1]
            else:
                continue
            along = np.subtract(points[1], tip)
            if _continues(forward, along):
                choices.add(tuple(points[1:]))
        if len(choices) == 1:
            extra = list(choices.pop())
            coords = extra[::-1] + coords if end == 0 else coords + extra
    return shapely.LineString(coords)


def _bend_span(course, station, width, marks, start, end):
    # Carry the core through a shallow bend if both shoulders can share
    # the change in level away from the fixed entrance.
    points = shapely.get_coordinates(course)
    shoulders = []
    for sign in (-1, 1):
        distance = sign * (marks - station)
        candidates = np.flatnonzero(distance > 0)[::sign]
        if len(candidates) < 2:
            continue
        i, j = candidates[:2]
        if not 4 * width <= distance[i] <= 10 * width:
            continue
        incoming = points[i] - points[i - sign]
        outgoing = points[j] - points[i]
        if not _continues(incoming, outgoing):
            continue
        reach = min(distance[i] + width, distance[j] - 1.5 * width)
        if reach <= distance[i]:
            continue
        if sign < 0:
            start = station - reach
        else:
            end = station + reach
        at = station + sign * (reach - 2 * width)
        stop = max(0, station + sign * (reach + 3.5 * width))
        run = substring(course, at, stop)
        shoulders.append(run.buffer(width, cap_style="flat"))
    if shoulders:
        spine = substring(course, max(0, start - 3.5 * width), end + 3.5 * width)
        yield substring(course, start, end), spine, shapely.union_all(shoulders)


def _spans(course, station, width):
    # Keep the entrance grade along each straight run. Reserve half a
    # width before a bend and two widths to return to the fixed terrain.
    points = shapely.get_coordinates(course)
    marks = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    before = station - marks[marks < station][-1]
    after = marks[marks > station][0] - station
    reach = np.minimum(
        [before, after], [station - 1.5 * width, course.length - station - 1.5 * width]
    )
    available = np.floor(reach / width - 0.5)
    # Shorten the run if protected uses or fixed grades block a longer fit.
    previous = None
    for cap in (10, 5, 2):
        left, right = np.clip(available, 2, cap) * width
        if previous == (left, right):
            continue
        previous = left, right
        start, end = station - left, station + right
        if cap == 10:
            yield from _bend_span(course, station, width, marks, start, end)
        yield (
            substring(course, start, end),
            substring(course, max(0, start - 3.5 * width), end + 3.5 * width),
            None,
        )


def _courses(ground, landing, axes):
    point = shapely.Point(landing.rim)
    for axis, width, limit, _ in axes:
        centre = axis.interpolate(axis.project(point))
        if abs(point.distance(centre) - width / 2) > 2e-6:
            continue
        inward = np.subtract(centre.coords[0], landing.rim) / (width / 2)
        if inward @ landing.direction < 0.999:
            continue
        across = landing.rim + np.outer(np.linspace(0, width, 9), inward)
        if not ground.extent.covers(shapely.LineString(across)):
            continue
        if (
            np.max(abs(np.diff(ground.height(across))))
            <= ROAD_CROSSFALL_LIMIT * width / 8
        ):
            continue
        course = _through_course(axis, width, axes)
        station = course.project(centre)
        if station < 2 * width or course.length - station < 2 * width:
            continue
        for core, spine, extra in _spans(course, station, width):
            yield course, width, limit, core, spine, extra


def landing_bench(
    ground, landing, axes, pavement, fixed, installed, window, *, context=None
):
    point = shapely.Point(landing.rim)
    for course, width, limit, core, spine, extra in _courses(ground, landing, axes):
        target = route_area(core, width)
        if not course.is_simple or not pavement.covers(target):
            continue
        side = spine.buffer(1.5 * width, single_sided=True)
        if side.covers(point):
            side = spine.buffer(-1.5 * width, single_sided=True)
        if extra is not None:
            side = side.union(extra)
        strip = route_area(spine, width)
        envelope = strip.union(side)
        # Leave longitudinal grade in reserve while steering across the
        # crossfall. Keep the original bounds on the straight fallback.
        approach_limit = limit if extra is None else THROUGH_COSINE * limit
        transition = (spine, width, approach_limit, strip, False)
        ordinary = (
            envelope,
            fixed.geometries[fixed.query(envelope, "intersects")],
            [(core, width, limit, target, True)],
            (),
        )
        extended = (
            junction_fit(course, core, width, limit, axes, envelope, context, pavement)
            if context is not None
            else ()
        )
        for area, nearby, rows, used in chain(extended, (ordinary,)):
            if not ground.extent.covers(area) or (
                window is not None and not window.covers(area)
            ):
                continue
            if any(
                line.intersects(area)
                for line in getattr(ground.source, "street_tram_lines", ())
            ):
                continue
            required = [
                bed
                for _, _, _, bed, mode in rows
                if mode is True or mode in (WalkGrade.CROSSING, WalkGrade.LANDING)
            ]
            rows.insert(1, transition)
            reserved = shapely.union_all(
                [
                    *nearby,
                    *(b.footprint for b in installed if area.intersects(b.footprint)),
                ]
            )
            # Keep other streets fixed beyond the junction. At the junction
            # each intersecting arm constrains the shared faces in its own frame.
            for other, span, grade, _ in axes:
                if (
                    not other.dwithin(area, span / 2)
                    or course.covers(other)
                    or any(other.equals(q) for q in used)
                ):
                    continue
                bed = route_area(other, span)
                if bed.intersection(target).area > 1e-6:
                    rows.append((other, span, grade, bed, True))
                    bed = bed.difference(strip)
                reserved = reserved.union(bed)
            parts = [
                part
                for part in shapely.get_parts(area.difference(reserved))
                if all(bed.difference(part).area < 1e-6 for bed in required)
            ]
            if len(parts) != 1:
                continue
            turns = crossing_turns(rows, parts[0]) if used else None
            if turns:
                try:
                    pads = turning_pads(turns, parts[0])
                    if pads is not None:
                        patch = _fit(ground, parts[0], turns, landing.rim, pads=pads)
                        if patch is not None:
                            return patch
                except (ValueError, shapely.GEOSException):
                    # A failed subdivision need not discard the sidewalk fit.
                    pass
                patch = _fit(ground, parts[0], turns, landing.rim)
                if patch is not None:
                    return patch
            patch = _fit(ground, parts[0], rows, landing.rim)
            if patch is not None:
                return patch
    return None


def _fit(ground, area, rows, origin, *, pads=None):
    for shoulder in (SHOULDER_GRADE, CUT_BANK_GRADE):
        result = fit_ground_profile(
            ground,
            area,
            rows,
            origin,
            crossfall=ROAD_CROSSFALL_LIMIT,
            shoulder_grade=shoulder,
            pads=pads,
        )
        if result is not None:
            patch, grade = result
            mesh = smooth_landing_shoulders(
                patch.mesh, ground.height, grade, (), match_boundary=True
            )
            return BridgeJunction(patch.footprint, mesh)
    return None
