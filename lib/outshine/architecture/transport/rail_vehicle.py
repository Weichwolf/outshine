"""Sample a rigid car on a planar running axis for generator clearance checks."""

import numpy as np
import shapely


def car_footprints(axis, *, length, width, pivot_spacing, step):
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
    count = int(np.ceil((axis.length - length) / step)) + 1
    stations = np.linspace(overhang, axis.length - pivot_spacing - overhang, count)
    rear = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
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
    return shapely.polygons(corners)


def passenger_clearance(
    area, axes, *, step, length=20.0, width=2.8, pivot_spacing=14.0, margin=0.05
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
        close = shapely.dwithin(cars, area, margin)
        if not close.any():
            continue
        spans = np.flatnonzero(close[1:] | close[:-1])
        if not len(spans):
            swept = cars[0]
        else:
            corners = shapely.get_coordinates(cars).reshape(len(cars), 5, 2)
            pairs = np.concatenate([corners[spans], corners[spans + 1]], axis=1)
            swept = shapely.union_all(shapely.convex_hull(shapely.linestrings(pairs)))
        conflicts.append(swept.buffer(radius, quad_segs=quadrants).simplify(tolerance))
    return shapely.union_all(conflicts)
