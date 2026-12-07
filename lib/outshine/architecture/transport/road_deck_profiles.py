"""Find the least smooth profile adjustment that clears the selected lower surfaces."""

import numpy as np

from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
    triangle_weights,
)


def minimum_deck_lift(surface, response, domain, lower, slab_depth):
    """Return the minimum nonnegative lift, or None for a blocked fixed contact."""
    lift = 0.0
    for floor, clearance in lower:
        xy, top_faces, floor_faces = surface_overlay(surface, floor, domain)
        if not len(xy):
            continue
        triangles = surface.triangles[top_faces]
        weights = triangle_weights(surface.vertices[triangles, :2], xy)
        sensitivity = (weights * response[triangles]).sum(axis=1)
        deficit = (
            face_height(floor, floor_faces, xy)
            + clearance
            + slab_depth
            - face_height(surface, top_faces, xy)
        )
        movable = sensitivity > 1e-12
        if np.any(deficit[~movable] > CONTACT_TOLERANCE_M):
            return None
        lift = max(
            lift, float(np.max(deficit[movable] / sensitivity[movable], initial=0.0))
        )
    return lift
