"""Sample a rigid car on a planar running axis for generator clearance checks."""

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.terrain.ground_surface import indexed_surface_elevations


def check_rail_heads(world, axis, *, spacing=RAIL_HEAD_SPACING_M, step=0.05):
    heads = indexed_surface_elevations(world["rail head"])
    bed = indexed_surface_elevations(world["rail ballast"])
    stations = np.arange(step, axis.length - step, step)
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    normal = np.gradient(xy, axis=0)[:, ::-1] * [1, -1]
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    for side in (-1, 1):
        rail = xy + side * normal * spacing / 2
        np.testing.assert_allclose(
            heads(rail) - bed(rail), RAIL_TOP_ABOVE_BED, atol=1e-5
        )
