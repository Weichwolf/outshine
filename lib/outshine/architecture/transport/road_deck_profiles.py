"""Fit a fixed-seat deck profile between retained transport surfaces."""

import numpy as np

from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
    triangle_weights,
)


def retained_deck_is_lower(surface, retained, overlap):
    xy, first, second = surface_overlay(surface, retained, overlap, boundary=True)
    if len(xy):
        difference = face_height(surface, first, xy) - face_height(retained, second, xy)
        if np.all(difference > CONTACT_TOLERANCE_M):
            return True
        if np.all(difference < -CONTACT_TOLERANCE_M):
            return False
    raise ValueError("The retained deck has no consistent vertical order")


def _minimum_adjustment(surface, response, domain, obstacles, direction, depth):
    bound = -np.inf
    for obstacle, clearance in obstacles:
        xy, seats, other = surface_overlay(surface, obstacle, domain)
        if not len(xy):
            continue
        triangles = surface.triangles[seats]
        weights = triangle_weights(surface.vertices[triangles, :2], xy)
        sensitivity = (weights * response[triangles]).sum(axis=1)
        difference = face_height(obstacle, other, xy) - face_height(surface, seats, xy)
        deficit = clearance + depth + direction * difference
        movable = sensitivity > 1e-12
        if np.any(deficit[~movable] > CONTACT_TOLERANCE_M):
            return np.inf
        bound = max(
            bound, np.max(deficit[movable] / sensitivity[movable], initial=-np.inf)
        )
    return bound


def minimum_deck_adjustment(surface, response, domain, lower, upper, slab_depth):
    lift = _minimum_adjustment(surface, response, domain, lower, 1, slab_depth)
    limit = -_minimum_adjustment(surface, response, domain, upper, -1, 0.0)
    if lift != np.inf and limit != -np.inf and lift <= limit:
        return float(np.clip(0.0, lift, limit))
    return None
