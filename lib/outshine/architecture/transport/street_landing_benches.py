"""Fit a through street across a landing while keeping the entrance edge fixed."""

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import route_area

from .bridge_junctions import BridgeJunction
from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .road_grades import SHOULDER_GRADE
from .road_landing_grades import fit_ground_profile, smooth_landing_shoulders

# Component limit for a constrained cut after ordinary shoulders fail.
CUT_BANK_GRADE = 1.2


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
            if along @ forward > 0.98 * np.linalg.norm(along) * np.linalg.norm(forward):
                choices.add(tuple(points[1:]))
        if len(choices) == 1:
            extra = list(choices.pop())
            coords = extra[::-1] + coords if end == 0 else coords + extra
    return shapely.LineString(coords)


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
        yield (
            substring(course, start, end),
            substring(course, max(0, start - 3.5 * width), end + 3.5 * width),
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
        for core, spine in _spans(course, station, width):
            yield course, width, limit, core, spine


def landing_bench(ground, landing, axes, pavement, fixed, installed, window):
    point = shapely.Point(landing.rim)
    for course, width, limit, core, spine in _courses(ground, landing, axes):
        target = route_area(core, width)
        if not course.is_simple or not pavement.covers(target):
            continue
        # Leave the whole entrance side at its existing elevation, including
        # side streets. Release the opposite bank up to the first fixed use.
        side = spine.buffer(1.5 * width, single_sided=True)
        if side.covers(point):
            side = spine.buffer(-1.5 * width, single_sided=True)
        strip = route_area(spine, width)
        envelope = strip.union(side)
        if not ground.extent.covers(envelope) or (
            window is not None and not window.covers(envelope)
        ):
            continue
        if any(
            line.intersects(envelope)
            for line in getattr(ground.source, "street_tram_lines", ())
        ):
            continue
        nearby = fixed.geometries[fixed.query(envelope, "intersects")]
        reserved = shapely.union_all(
            [
                *nearby,
                *(b.footprint for b in installed if envelope.intersects(b.footprint)),
            ]
        )
        rows = [(core, width, limit, target, True), (spine, width, limit, strip, False)]
        # Keep other streets fixed beyond the junction. At the junction
        # each intersecting arm constrains the shared faces in its own frame.
        for other, span, grade, _ in axes:
            if not other.dwithin(envelope, span / 2) or course.covers(other):
                continue
            bed = route_area(other, span)
            if bed.intersection(target).area > 1e-6:
                rows.append((other, span, grade, bed, True))
                bed = bed.difference(strip)
            reserved = reserved.union(bed)
        parts = [
            part
            for part in shapely.get_parts(envelope.difference(reserved))
            if target.difference(part).area < 1e-6
        ]
        if len(parts) != 1:
            continue
        patch = _fit(ground, parts[0], rows, landing.rim)
        if patch is not None:
            return patch
    return None


def _fit(ground, area, rows, origin):
    for shoulder in (SHOULDER_GRADE, CUT_BANK_GRADE):
        result = fit_ground_profile(
            ground,
            area,
            rows,
            origin,
            crossfall=ROAD_CROSSFALL_LIMIT,
            shoulder_grade=shoulder,
        )
        if result is not None:
            patch, grade = result
            mesh = smooth_landing_shoulders(
                patch.mesh, ground.height, grade, (), match_boundary=True
            )
            return BridgeJunction(patch.footprint, mesh)
    return None
