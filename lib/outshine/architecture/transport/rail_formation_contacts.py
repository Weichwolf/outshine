"""Preserve the original ballast and hardware beyond a fitted rail contact."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.affinity import affine_transform

from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    RAIL_CONTACT_TOLERANCE_M,
)
from outshine.geometry.mesh_crop import crop_triangles


def _retained_axes(formation, tail, centre, forward):
    axes = formation.running_axes
    if not axes:
        return axes
    layout = formation.layout
    if layout is None or layout.turnouts or layout.diamonds or axes != layout.ordinary:
        return None
    owners = [
        axis for axis in axes if axis.buffer(RAIL_CONTACT_TOLERANCE_M).covers(tail)
    ]
    if len(owners) != 1:
        return None
    (owner,) = owners
    independent = tuple(axis for axis in axes if axis is not owner)
    if any(
        np.min((np.asarray(axis.coords) - centre) @ forward) < BALLAST_WIDTH / 2
        for axis in independent
    ):
        return None
    return (tail, *independent)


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
    axes = _retained_axes(formation, tail, centre, forward)
    if axes is None:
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
            running_axes=axes,
            layout=replace(formation.layout, ordinary=axes)
            if axes
            else formation.layout,
            open_ends=(
                *(edge for edge in formation.open_ends if extent.dwithin(edge, margin)),
                anchor.section,
            ),
        ),
        tuple(cropped),
    )
