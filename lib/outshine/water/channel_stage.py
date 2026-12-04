"""Fit a fallback wet footprint inside an intermittent channel envelope."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.geometry.polygons import polygons
from outshine.geometry.triangle_clip import clip_triangles
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import lattice
from outshine.water.connected_water import OPEN_CHANNEL
from outshine.water.shore_grade import NATURAL_BANK_GRADE, SHORE_REACH_M

# Allow modest elevation error on a coarse DEM. Switch to fitting the wet
# extent only when the mapped bank would require a much deeper terrain cut.
STAGE_TOLERANCE_M = 1.0
MAX_BANK_CUT_M = NATURAL_BANK_GRADE * SHORE_REACH_M
GRID_STEP_M = 8.0
MAX_GRID_INTERVALS = 512


def terrain_supported_channel_stages(source, bodies, height):
    for body in bodies:
        if (
            body.intermittent and body.water_class in OPEN_CHANNEL
            and body.profile is None and body.control is None
        ):
            footprint = supported_footprint(source, body, height)
            if footprint is not body.footprint:
                yield from (replace(body, footprint=part) for part in polygons(footprint))
                continue
        yield body


def supported_footprint(source, body, height):
    footprint = body.footprint
    bank = shapely.get_coordinates(shapely.segmentize(footprint.boundary, GRID_STEP_M))
    # Both values use the source elevation datum before conversion to the
    # local curved mesh, just as in the fallback stage estimator.
    rise = height(bank) - body.level
    if not np.any(rise > MAX_BANK_CUT_M):
        return footprint

    lower, upper = np.array(footprint.bounds).reshape(2, 2)
    step = max(GRID_STEP_M, float(np.max(upper - lower)) / MAX_GRID_INTERVALS)
    # Anchor the contour lattice geographically so a small view shift does
    # not rotate or translate the sampled bank with the camera.
    origin = np.array([source.lon, source.lat]) * source.metres
    axes = [
        np.arange(np.floor(lo / step), np.ceil(hi / step) + 1) * step - offset
        for lo, hi, offset in zip(lower + origin, upper + origin, origin, strict=True)
    ]
    vertices, quads = lattice(*axes, lambda xy: np.zeros(len(xy)))
    xy = vertices[:, :2]
    depth = body.level + STAGE_TOLERANCE_M - height(xy)
    # Unknown land heights supply no evidence for moving the mapped contact.
    depth = np.where(np.isfinite(depth), depth, 0.0)
    points, faces = clip_triangles(xy, terrain_triangles(quads), depth)
    pieces = shapely.polygons(points[faces])
    supported = shapely.union_all(pieces[shapely.area(pieces) > 1e-10], grid_size=1e-6)
    return footprint.intersection(supported)
