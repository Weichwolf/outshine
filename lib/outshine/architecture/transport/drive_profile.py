"""Bound the grade of a rising aisle with level overlapping landings."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.service_maneuver import WHEELBASE_M


@dataclass(frozen=True)
class DriveProfile:
    sections: np.ndarray
    peak_grade: float
    lower_end: int
    upper_start: int


def strip_polygon(edges):
    return shapely.Polygon(np.vstack((edges[:, 0], edges[::-1, 1])))


def _sections(axis, width):
    xy = shapely.get_coordinates(shapely.remove_repeated_points(axis))
    delta = np.diff(xy, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    if not len(lengths) or np.any(lengths == 0):
        return None
    tangent = delta / lengths[:, None]
    normals = tangent[:, ::-1] * [-1, 1]
    scale = 1 + (tangent[1:] * tangent[:-1]).sum(axis=1)
    if np.any(scale <= 1e-10):
        return None
    joins = (normals[:-1] + normals[1:]) / scale[:, None]
    miter = np.vstack((normals[0], joins, normals[-1]))
    edges = xy[:, None] + miter[:, None] * np.array([[-width / 2], [width / 2]])
    steps = np.ceil(lengths / (WHEELBASE_M / 2)).astype(int)
    return np.concatenate(
        [
            *[
                np.linspace(a, b, n, endpoint=False)
                for a, b, n in zip(edges, edges[1:], steps)
            ],
            edges[-1:],
        ]
    )


def _runs(edges):
    # Each triangle is level along one section. Its grade is rise divided
    # by the perpendicular distance of the opposite corner to that section.
    across = edges[:, 1] - edges[:, 0]
    forward = across[:, ::-1] * [1, -1]
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    travel = np.diff(edges, axis=0)
    return np.minimum(
        (forward[:-1] * travel[:, 0]).sum(1), (forward[1:] * travel[:, 1]).sum(1)
    )


def fit_drive_profile(axis, *, width, rise):
    """Return the slope needed for full separation at every projected overlap."""
    if not (width > 0 and rise > 0 and np.isfinite([width, rise]).all()):
        raise ValueError("positive finite width and rise required")
    edges = _sections(axis, width)
    if edges is None:
        return None
    run = _runs(edges)
    if np.any(run <= 0):
        return None
    panels = shapely.polygons(np.concatenate([edges[:-1], edges[1:, ::-1]], axis=1))
    if not shapely.is_valid(panels).all():
        return None
    i, j = shapely.STRtree(panels).query(panels, "intersects")
    distinct = j > i + 1
    if not distinct.any():
        return None
    start = int(i[distinct].max() + 1)
    stop = int(j[distinct].min())
    if start >= stop:
        return None
    # Ease over one wheelbase at both ends of the free run.
    distance = np.cumsum(run[start:stop])
    centres = distance - run[start:stop] / 2
    blend = np.minimum(1, np.minimum(centres, distance[-1] - centres) / WHEELBASE_M)
    increments = run[start:stop] * blend**2 * (3 - 2 * blend)
    increments *= rise / increments.sum()
    height = np.zeros(len(edges))
    height[start + 1 : stop + 1] = increments.cumsum()
    height[stop:] = rise
    return DriveProfile(
        np.dstack([edges, np.repeat(height[:, None], 2, axis=1)]),
        float((increments / run[start:stop]).max()),
        start,
        stop,
    )
