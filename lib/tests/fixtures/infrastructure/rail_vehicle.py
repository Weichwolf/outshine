"""Sample a rigid car on a planar running axis for generator clearance checks."""

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_vehicle import car_poses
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


def crossing_vehicle_floor(
    world, surface, axis, *, length, width, wheelbase, step, base_height
):
    """Place a rigid car on the emitted running heads of the selected crossing."""
    footprint, rear, chord = car_poses(
        axis, length=length, width=width, pivot_spacing=wheelbase, step=step
    )
    datum = indexed_surface_elevations((surface.vertices, surface.triangles))
    heads = indexed_surface_elevations(world["rail head"])
    pivots = shapely.points(np.vstack((rear, rear + chord)))
    levels = []
    for side in (-1, 1):
        edge = axis.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
        stations = shapely.line_locate_point(edge, pivots)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(edge, stations))
        expected = datum(xy)
        # A higher track can cross the same XY. A lower one cannot fill a gap.
        heights = heads(xy, ceiling=expected + 0.001)
        if not np.all(np.isfinite(expected) & (abs(heights - expected) <= 0.001)):
            raise ValueError("missing running head at the selected crossing level")
        levels.append(heights)
    back, front = np.split(np.mean(levels, axis=0), 2)
    corners = shapely.get_coordinates(footprint).reshape(-1, 5, 2)[:, :4]
    fraction = np.einsum("nji,ni->nj", corners - rear[:, None], chord) / wheelbase**2
    z = back[:, None] + fraction * (front - back)[:, None] + base_height
    return np.dstack((corners, z))
