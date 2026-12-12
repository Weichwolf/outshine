"""Fit closely spaced switch bends together inside the tram corridor."""

import numpy as np
import shapely

from .rail_hardware import RailRecipe
from .rail_turnouts import minimum_switch_stem
from .tram_curves import CHORD_ERROR_M, MAXIMUM_SHIFT_M, MINIMUM_RADIUS_M
from .tram_routes import TRAM_BED_WIDTH_M


def _mean_curve(xy, spans, half):
    """Integrate a moving mean of unit tangents, quadratic between window events."""
    knots = np.r_[0, np.cumsum(spans)]
    inner = knots[1:-1]
    stations = np.unique(np.r_[0, inner - half, inner + half, knots[-1]])
    segments = np.diff(xy, axis=0)

    def position(t):
        i = np.searchsorted(inner, t)
        return xy[i] + segments[i] * ((t - knots[i]) / spans[i])[:, None]

    velocity = (position(stations + half) - position(stations - half)) / (2 * half)
    dt = np.diff(stations)
    delta = np.diff(velocity, axis=0)
    magnitude = np.linalg.norm(delta, axis=1)
    start = velocity[:-1]
    # Peak curvature occurs at minimum speed within each quadratic piece.
    t = np.clip(-np.sum(start * delta, axis=1) / np.maximum(magnitude**2, 1e-24), 0, 1)
    speed = np.linalg.norm(start + delta * t[:, None], axis=1)
    cross = np.abs(start[:, 0] * delta[:, 1] - start[:, 1] * delta[:, 0])
    if np.any(speed < 1e-6) or np.any(cross * MINIMUM_RADIUS_M > dt * speed**3):
        return None
    counts = np.maximum(
        1, np.ceil(np.sqrt(dt * magnitude / (8 * CHORD_ERROR_M))).astype(int)
    )
    i = np.repeat(np.arange(len(dt)), counts)
    u = (np.arange(len(i)) - (np.cumsum(counts) - counts)[i] + 0.5) / counts[i]
    steps = (start[i] + u[:, None] * delta[i]) * (dt[i] / counts[i])[:, None]
    points = xy[0] + np.vstack(([0, 0], np.cumsum(steps, axis=0)))
    points[-1] = xy[-1]
    return points


def compound_exit(stem, exit):
    """Stop at the first long tangent so unrelated bends and tie-ins stay fixed."""
    spans = np.linalg.norm(np.diff(exit, axis=0), axis=1)
    gaps = np.flatnonzero(spans >= MINIMUM_RADIUS_M)
    if not gaps.size or gaps[0] == 0:
        return None
    end = gaps[0] + 1
    xy = np.vstack((stem[1], exit[: end + 1]))
    lengths = np.linalg.norm(np.diff(xy, axis=0), axis=1)
    if lengths.min() <= CHORD_ERROR_M:
        return None
    available = min(
        lengths[0] - minimum_switch_stem(RailRecipe()), lengths[-1] - CHORD_ERROR_M
    )
    for half in MINIMUM_RADIUS_M * np.array([0.25, 0.5, 2 / 3, 1.0]):
        if half > available:
            break
        points = _mean_curve(xy, lengths, half)
        if points is None:
            continue
        arc = shapely.LineString(points)
        if (
            arc.hausdorff_distance(shapely.LineString(xy))
            > TRAM_BED_WIDTH_M / 2 + MAXIMUM_SHIFT_M
        ):
            continue
        path = shapely.LineString(np.vstack((stem[:1:-1], points, exit[end + 1 :])))
        if path.is_simple:
            return path, shapely.LineString(points[1:-1])
    return None


def tram_exit_fitter(graph, courses, features):
    locked = {pair.rail for pair in graph.contacts}
    locked.update(portal.ground for portal in graph.portals)
    locked.update(join.lower for join in graph.rail_layer_joins)
    obstacles = None

    def fit(index, stem, exit):
        nonlocal obstacles
        nodes, line = courses[index]
        if len(nodes) != len(line.coords) or any(
            n in locked or n.cut is not None for n in nodes[1:-1]
        ):
            return None
        candidate = compound_exit(stem, exit)
        if candidate is None:
            return None
        if obstacles is None:
            obstacles = shapely.STRtree(
                [geom for name, geom, _ in features if name in ("building", "water")]
            )
        if obstacles.query(candidate[1], "dwithin", TRAM_BED_WIDTH_M / 2).size:
            return None
        return candidate

    return fit
