"""Sample a rigid car on a planar running axis for generator clearance checks."""

import numpy as np
import shapely
from shapely.ops import substring

CAR_LENGTH_M = 20.0
CAR_WIDTH_M = 2.8
PIVOT_SPACING_M = 14.0
CAR_MARGIN_M = 0.05
# Reference car specification: bidirectional levelling travel at each bogie.
LEVELLING_TRAVEL_M = 0.10


def stopped_floor(nominal, landing, *, max_grade, travel=LEVELLING_TRAVEL_M):
    """Fit one rigid floor through the two bogies at the door stations."""
    lower, upper = nominal - travel, nominal + travel
    target = np.clip(landing, lower, upper)
    rise = target[1] - target[0]
    limit = max_grade * PIVOT_SPACING_M
    if abs(rise) <= limit:
        return target
    half = np.copysign(limit / 2, rise)
    offsets = np.array([-half, half])
    lo, hi = (lower - offsets).max(), (upper - offsets).min()
    if lo > hi:
        return None
    return np.clip(landing.mean(), lo, hi) + offsets


def car_poses(axis, *, length, width, pivot_spacing, step, anchor=None):
    if not (0 < pivot_spacing <= length <= axis.length and width > 0 and step > 0):
        raise ValueError("a complete car and positive sampling interval are required")
    xy = np.asarray(axis.coords)
    edges = np.diff(xy, axis=0)
    spans = np.linalg.norm(edges, axis=1)
    if np.any(spans == 0):
        raise ValueError("duplicate track vertex")
    directions = edges / spans[:, None]
    knots = np.r_[0, np.cumsum(spans)]
    overhang = (length - pivot_spacing) / 2
    end = axis.length - pivot_spacing - overhang
    if anchor is None:
        count = int(np.ceil((axis.length - length) / step)) + 1
        stations = np.linspace(overhang, end, count)
    else:
        # Extend the terminal tangent when the platform centre lies past
        # this track fragment. Cropping the other end must not rephase it.
        station = axis.project(shapely.Point(anchor))
        if station == 0 or station == axis.length:
            i = 0 if station == 0 else -1
            station += (anchor - xy[i]) @ directions[i]
        origin = station - pivot_spacing / 2
        first = np.ceil((overhang - origin) / step)
        last = np.floor((end - origin) / step)
        stations = origin + np.arange(first, last + 1) * step
        if not len(stations):
            stations = np.array([(overhang + end) / 2])
        count = len(stations)
    rear_segment = np.searchsorted(knots[1:], stations)
    rear = (
        xy[rear_segment]
        + directions[rear_segment] * (stations - knots[rear_segment])[:, None]
    )
    # The first forward intersection with the pivot circle fixes the rigid wheelbase.
    segment = np.searchsorted(knots[1:], stations + pivot_spacing)
    segment = np.minimum(segment, len(spans) - 1)
    pending = np.arange(count)
    while pending.size:
        short = (
            np.linalg.norm(xy[segment[pending] + 1] - rear[pending], axis=1)
            < pivot_spacing
        )
        pending = pending[short]
        segment[pending] += 1
        pending = pending[segment[pending] < len(spans)]
    valid = segment < len(spans)
    rear, segment = rear[valid], segment[valid]
    tangent = directions[segment]
    normal = tangent[:, ::-1] * [-1, 1]
    offset = np.sum((xy[segment] - rear) * normal, axis=1)
    along = np.sqrt(np.maximum(0, pivot_spacing**2 - offset**2))
    chord = along[:, None] * tangent + offset[:, None] * normal
    centre = rear + chord / 2
    half = chord * (length / (2 * pivot_spacing))
    side = chord[:, ::-1] * [-1, 1] * (width / (2 * pivot_spacing))
    corners = centre[:, None, :] + np.stack(
        (half + side, half - side, -half - side, -half + side), axis=1
    )
    return shapely.polygons(corners), rear, chord


def car_footprints(axis, *, length, width, pivot_spacing, step):
    return car_poses(
        axis, length=length, width=width, pivot_spacing=pivot_spacing, step=step
    )[0]


def _swept_sections(cars):
    if len(cars) < 2:
        return cars
    corners = shapely.get_coordinates(cars).reshape(len(cars), 5, 2)[:, :4]
    pairs = np.concatenate([corners[:-1], corners[1:]], axis=1)
    return shapely.convex_hull(shapely.linestrings(pairs))


def passenger_clearance(
    area,
    axes,
    *,
    step,
    length=CAR_LENGTH_M,
    width=CAR_WIDTH_M,
    pivot_spacing=PIVOT_SPACING_M,
    margin=CAR_MARGIN_M,
):
    """Reserve a sampled passenger car envelope where it approaches the platform."""
    # Leave room for simplified corners and the inscribed buffer chords.
    tolerance = min(0.001, margin)
    quadrants = 16
    radius = (margin + tolerance) / np.cos(np.pi / (4 * quadrants))
    conflicts = []
    for axis in axes:
        if axis.length < length:
            continue
        cars = car_footprints(
            axis, length=length, width=width, pivot_spacing=pivot_spacing, step=step
        )
        sections = _swept_sections(cars)
        close = shapely.dwithin(sections, area, margin)
        if not close.any():
            continue
        swept = shapely.union_all(sections[close])
        conflicts.append(swept.buffer(radius, quad_segs=quadrants).simplify(tolerance))
    return shapely.union_all(conflicts)


def passenger_path_clear(axis, obstacles):
    if obstacles.is_empty:
        return True
    axis = shapely.remove_repeated_points(axis)
    return passenger_clearance(obstacles, (axis, axis.reverse()), step=0.25).is_empty


def _tight_bends(axis, half_width):
    """Skip stretches whose tangent variation bounds the car inside the bed."""
    room = half_width - CAR_WIDTH_M / 2 - CAR_MARGIN_M
    if room <= 0:
        yield axis
        return
    # For a heading range a, the chord deviates from the rail by at most
    # half the pivot spacing times tan(a/2). Each end adds overhang*tan(a).
    overhang = (CAR_LENGTH_M - PIVOT_SPACING_M) / 2
    angle = min(2 * np.arctan2(room, PIVOT_SPACING_M / 2), np.arctan2(room, overhang))
    reach = CAR_LENGTH_M / np.cos(angle)
    edges = np.diff(np.asarray(axis.coords), axis=0)
    turns = abs(np.diff(np.unwrap(np.arctan2(edges[:, 1], edges[:, 0]))))
    changes = np.r_[0, np.cumsum(turns)]
    if changes[-1] <= angle:
        return
    knots = np.cumsum(np.linalg.norm(edges, axis=1))[:-1]
    ends = np.searchsorted(knots, knots + reach, side="right")
    hot = knots[changes[ends] - changes[:-1] > angle]
    if not len(hot):
        return
    for group in np.split(hot, np.flatnonzero(np.diff(hot) > 2 * reach) + 1):
        start = max(0, group[0] - reach)
        stop = min(axis.length, group[-1] + reach)
        yield substring(axis, start, stop)


def passenger_reservation(axis, half_width):
    """Extend the construction setback only where the car swings beyond it."""
    bed = axis.buffer(half_width, cap_style="square", join_style="mitre")
    if axis.length < CAR_LENGTH_M or len(axis.coords) < 3:
        return bed
    bends = tuple(_tight_bends(shapely.remove_repeated_points(axis), half_width))
    if not bends:
        return bed
    outside = shapely.box(*bed.bounds).buffer(CAR_LENGTH_M / 2).difference(bed)
    paths = (direction for bend in bends for direction in (bend, bend.reverse()))
    sweep = passenger_clearance(outside, paths, step=0.25)
    return bed if sweep.is_empty else bed.union(sweep)


def ballast_clearance(axis, footprint, half_width, extent):
    """Keep retaining walls outside the car at track ends and in tight curves."""
    if axis.length < CAR_LENGTH_M:
        return shapely.Polygon()
    paths = list(_tight_bends(axis, half_width))
    for direction in (axis, axis.reverse()):
        tip = shapely.Point(direction.coords[0])
        if extent.boundary.dwithin(tip, half_width + 1e-6):
            paths.append(
                substring(direction, 0, min(direction.length, 2 * CAR_LENGTH_M))
            )
        elif footprint.boundary.dwithin(tip, CAR_MARGIN_M):
            # Include the margin so interpolation cannot round below one car length.
            paths.append(
                substring(
                    direction, 0, min(direction.length, CAR_LENGTH_M + CAR_MARGIN_M)
                )
            )
    if not paths:
        return shapely.Polygon()
    outside = extent.difference(footprint)
    directions = (direction for path in paths for direction in (path, path.reverse()))
    return passenger_clearance(outside, directions, step=0.25).intersection(outside)
