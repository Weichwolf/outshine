"""Select non-overlapping approaches for paired urban tunnel bores."""

from itertools import product

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import at_grade_width, route_area

from .elevated_rail import TRACK_HALF_WIDTH
from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .rail_approaches import MAXIMUM_RAIL_GRADE
from .road_grades import GRADE_LIMITS
from .tram_grades import (
    TRAM_CROSSLEVEL_M,
    TRAM_GRADE_LIMIT,
)
from .tram_rails import RAIL_HEAD_SPACING_M, TRAM_BED_WIDTH_M

LANE_WIDTH = 3.2
ALIGNMENT_MARGIN = 0.27
MAX_AXIS_SHIFT = 0.28
RESAMPLE_METRES = 4.0
PLATFORM_GRADE = 0.03
PLATFORM_CROSSFALL = 0.025


def _road_width(tags, nominal):
    lanes = tags.get("lanes")
    if (lanes is not None and str(lanes) != "1") or tags.get("width") is not None:
        return nominal
    if lanes is not None or tags.get("oneway") in (1, -1, "1", "-1", "yes", "reverse"):
        return min(nominal, LANE_WIDTH)
    return nominal


def _platform_strip(outline, area):
    hull = shapely.get_coordinates(outline.convex_hull)
    sides = np.diff(hull, axis=0)
    lengths = np.linalg.norm(sides, axis=1)
    if len(sides) < 3 or not np.all(lengths > 0):
        return None
    _, axes = np.linalg.eigh((sides / lengths[:, None]).T @ sides)
    along = axes[:, 1]
    across = axes[:, 0]
    width = np.ptp(hull @ across)
    span = np.ptp(hull @ along)
    if width <= 0 or span < 2 * width:
        return None
    points = shapely.get_coordinates(area)
    projected = points @ along
    offset = points @ across
    width = np.ptp(offset)
    if width <= 0:
        return None
    ends = (
        np.array([projected.min(), projected.max()])[:, None] * along
        + (offset.min() + offset.max()) / 2 * across
    )
    return shapely.LineString(ends), width, PLATFORM_GRADE, PLATFORM_CROSSFALL


def upper_routes(features, domain, lower, *, platform_contact=None):
    double = LANE_WIDTH * 2
    influence = shapely.union_all(sorted(lower, key=lambda line: line.wkb)).buffer(
        double, quad_segs=2
    )
    surfaces, corridors, stationary, widths = [], [], [], {}
    for layer, geometry, tags in features:
        if layer != "transportation" or tags.get("brunnel") or tags.get("layer"):
            continue
        kind = tags.get("class")
        rail = kind in {"transit", "rail"}
        nominal = TRACK_HALF_WIDTH * 2 if rail else at_grade_width(tags)
        if nominal is None or not geometry.intersects(domain):
            continue
        for line in shapely.get_parts(geometry):
            if not line.intersects(domain):
                continue
            if line.geom_type == "Polygon":
                area = line.intersection(domain)
                surfaces.append(area)
                strip = None
                if (
                    platform_contact is not None
                    and tags.get("subclass") == "platform"
                    and area.intersects(platform_contact)
                ):
                    strip = _platform_strip(line, area)
                if strip is None:
                    stationary.append(area)
                else:
                    corridors.append(strip)
                continue
            if line.geom_type != "LineString":
                continue
            key = shapely.normalize(line)
            if key in lower:
                widths[key] = LANE_WIDTH
                continue
            width = nominal
            if kind in GRADE_LIMITS and line.intersects(influence):
                width = _road_width(tags, nominal)
                if width != nominal:
                    widths[key] = width
            clipped = line.intersection(domain)
            for part in shapely.get_parts(clipped):
                if part.geom_type != "LineString" or part.is_empty:
                    continue
                surfaces.append(route_area(part, width))
                if rail:
                    tram = tags.get("subclass") == "tram"
                    track_width = TRAM_BED_WIDTH_M if tram else width
                    grade = TRAM_GRADE_LIMIT if tram else MAXIMUM_RAIL_GRADE
                    corridors.append(
                        (
                            part,
                            track_width,
                            grade,
                            TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M,
                        )
                    )
                if kind in GRADE_LIMITS:
                    corridors.append(
                        (part, width, GRADE_LIMITS[kind], ROAD_CROSSFALL_LIMIT)
                    )
    return surfaces, corridors, stationary, widths


def separated_approach(line, neighbour, length):
    line = substring(line, 0, length)
    if line.geom_type != "LineString":
        return line
    xy = np.asarray(line.coords)
    knots = np.r_[0, np.linalg.norm(np.diff(xy, axis=0), axis=1).cumsum()]
    regular = np.arange(RESAMPLE_METRES, knots[-1], RESAMPLE_METRES)
    if len(regular):
        regular = regular[np.min(abs(regular[:, None] - knots), axis=1) > 0.05]
    station = np.sort(np.r_[knots, regular])
    samples = shapely.line_interpolate_point(line, station)
    nearest = shapely.line_interpolate_point(
        neighbour, shapely.line_locate_point(neighbour, samples)
    )
    xy = shapely.get_coordinates(samples)
    difference = xy - shapely.get_coordinates(nearest)
    spacing = np.linalg.norm(difference, axis=1)
    amount = np.clip(
        (LANE_WIDTH + ALIGNMENT_MARGIN - spacing) * 0.55, 0, MAX_AXIS_SHIFT
    )
    amount *= np.clip(
        np.minimum(station, station[-1] - station) / (2 * LANE_WIDTH), 0, 1
    )
    direction = np.divide(
        difference,
        spacing[:, None],
        out=np.zeros_like(difference),
        where=spacing[:, None] > 1e-6,
    )
    return shapely.LineString(xy + amount[:, None] * direction)


def approach_lengths(line, width, reach, protected, domain):
    safe = domain.buffer(-width / 2).difference(protected.buffer(width / 2))
    start = shapely.Point(line.coords[0])
    candidates = shapely.get_parts(
        substring(line, 0, min(reach, line.length)).intersection(safe)
    )
    lengths = [
        part.length
        for part in candidates
        if part.geom_type == "LineString" and part.distance(start) < 1e-6
    ]
    if not lengths:
        return ()
    limit = max(lengths)
    return np.unique(np.r_[np.arange(width, limit, 2 * width), limit])


def tunnel_routes(bore, approaches, left, right):
    bore_length = bore.length
    for before, after in sorted(product(*approaches), key=sum):
        yield (
            shapely.LineString(
                [
                    *shapely.reverse(substring(left, 0, before)).coords[:-1],
                    *bore.coords,
                    *substring(right, 0, after).coords[1:],
                ]
            ),
            (before, before + bore_length),
        )


def paired_routes(pair, road_cover, domain, reach, expanded, height):
    width = LANE_WIDTH
    lead = [item.approaches for item in pair]
    start = shapely.Point(pair[0].bore.coords[0])
    if start.distance(shapely.Point(pair[1].bore.coords[0])) > start.distance(
        shapely.Point(pair[1].bore.coords[-1])
    ):
        lead[1] = lead[1][::-1]
        reverse_second = True
    else:
        reverse_second = False
    rises = [
        np.mean(
            [
                np.diff(
                    height(
                        np.asarray([line.coords[0], line.interpolate(reach).coords[0]])
                    )
                )[0]
                for line in side
            ]
        )
        for side in zip(*lead, strict=True)
    ]
    uphill = int(np.argmax(rises))
    budgets = [
        tuple(expanded if side == uphill else reach for side in range(2)),
        (reach, reach),
        (expanded, expanded),
    ]
    for budget in budgets:
        options = [
            tuple(
                approach_lengths(line, width, length, road_cover, domain)
                for line, length in zip(ends, budget, strict=True)
            )
            for ends in lead
        ]
        if any(not len(lengths) for ends in options for lengths in ends):
            continue
        limits = np.min([[lengths[-1] for lengths in ends] for ends in options], axis=0)
        for factor in (0.86, 0.96):
            lengths = factor * limits
            approaches = [
                tuple(
                    separated_approach(line, neighbour, length)
                    for line, neighbour, length in zip(
                        ends, other, lengths, strict=True
                    )
                )
                for ends, other in ((lead[0], lead[1]), (lead[1], lead[0]))
            ]
            if reverse_second:
                approaches[1] = approaches[1][::-1]
            yield tuple(
                next(tunnel_routes(item.bore, ([a.length], [b.length]), a, b))
                for item, (a, b) in zip(pair, approaches, strict=True)
            )
