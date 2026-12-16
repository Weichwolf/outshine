"""Test steering and lateral body clearance on a ramp between straight landings."""

import numpy as np
import shapely
from outshine.architecture.transport.service_maneuver import (
    FIRST_TURN_RADIUS_M,
    SWEEP_MARGIN_M,
    VEHICLE_LENGTH_OFFSETS_M,
    ServiceManeuver,
    fit_service_turn,
)


def steer(axis, radius=FIRST_TURN_RADIUS_M):
    xy = shapely.get_coordinates(shapely.remove_repeated_points(axis))
    delta = np.diff(xy, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    if (
        not len(lengths)
        or np.any(lengths == 0)
        or not np.isfinite(radius)
        or radius < FIRST_TURN_RADIUS_M
    ):
        return None
    tangent = delta / lengths[:, None]
    angles = np.arccos(np.clip((tangent[1:] * tangent[:-1]).sum(1), -1, 1))
    trim = radius * np.tan(angles / 2)
    if np.any(np.r_[trim, 0] + np.r_[0, trim] > lengths):
        return None
    points = [xy[:1]]
    directions = [tangent[:1]]
    for i in np.flatnonzero(angles > 1e-8):
        arc = fit_service_turn(tangent[i], tangent[i + 1], xy[i + 1], xy[i + 2], radius)
        if arc is None:
            return None
        points.append(arc.centres[:-1])
        directions.append(arc.directions[:-1])
    return ServiceManeuver(
        np.vstack([*points, xy[-1:]]), np.vstack([*directions, tangent[-1:]]), radius
    )


def _strip(edges):
    return shapely.Polygon(np.vstack((edges[:, 0], edges[::-1, 1])))


def fits_drive(path, profile):
    """Keep the lower and upper sheets separate even where they overlap in plan."""
    edges = profile.sections[:, :, :2]
    overhang = abs(VEHICLE_LENGTH_OFFSETS_M).max() + 2 * SWEEP_MARGIN_M
    start = edges[0] - path.directions[0] * overhang
    end = edges[-1] + path.directions[-1] * overhang
    lower = _strip(np.concatenate([start[None], edges[: profile.upper_start]]))
    upper = _strip(np.concatenate([edges[profile.lower_end + 1 :], end[None]]))
    if not lower.is_valid or not upper.is_valid:
        return False
    hulls = path.envelope()
    lower_ok = np.logical_and.accumulate(shapely.covers(lower, hulls))
    upper_ok = np.logical_and.accumulate(shapely.covers(upper, hulls)[::-1])[::-1]
    return bool(np.any(lower_ok[:-1] & upper_ok[1:]))
