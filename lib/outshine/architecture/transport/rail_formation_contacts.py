"""Preserve the original ballast and hardware beyond a fitted rail contact."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.affinity import affine_transform

from outshine.geometry.mesh_crop import crop_triangles

from .rail_approaches import RAIL_CONTACT_TOLERANCE_M


def retain_rail_tail(formation, products, tail, anchor):
    centre, inner = np.asarray(anchor.continuation.coords[:2])
    forward = centre - inner
    forward /= np.linalg.norm(forward)
    frame = np.stack((forward, forward[::-1] * [-1, 1]))
    local = affine_transform(formation.footprint, (*frame.ravel(), *(-frame @ centre)))
    _, low, end, high = local.bounds
    margin = RAIL_CONTACT_TOLERANCE_M
    window = shapely.box(0, low - margin, end + margin, high + margin)
    half = affine_transform(window, (*frame.T.ravel(), *centre))
    extent = formation.footprint.intersection(half)
    if extent.geom_type != "Polygon" or not extent.buffer(margin).covers(tail):
        return None
    cropped = []
    for material, vertices, faces in products:
        points = vertices.copy()
        points[:, :2] = (points[:, :2] - centre) @ frame.T
        points, triangles = crop_triangles(points, faces, window.bounds)
        points[:, :2] = points[:, :2] @ frame + centre
        cropped.append((material, points, triangles))
    return (
        replace(
            formation,
            footprint=extent,
            centreline=np.asarray(tail.coords),
            open_ends=(*formation.open_ends, anchor.section),
        ),
        tuple(cropped),
    )
