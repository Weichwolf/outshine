"""Check vehicle poses against emitted running heads and surrounding surfaces."""

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import (
    RAIL_SECTION_HEIGHT,
    RAIL_TOP_ABOVE_BED,
)
from outshine.architecture.transport.rail_parameters import RAIL_CONTACT_TOLERANCE_M
from outshine.architecture.transport.rail_vehicle import car_poses
from outshine.architecture.transport.tram_rails import (
    RAIL_HEAD_SPACING_M,
    track_offsets,
)
from outshine.architecture.transport.tram_routes import TRAM_BODY_WIDTH_M
from outshine.geometry.clearance_cut import ClearanceCut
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
    datum = indexed_surface_elevations((surface.vertices, surface.triangles))
    return _floor(
        indexed_surface_elevations(world["rail head"]),
        axis,
        length,
        width,
        wheelbase,
        step,
        base_height,
        datum,
    )


def wheel_paths(axis):
    heads = track_offsets([axis], RAIL_HEAD_SPACING_M / 2)
    if any(head.is_empty or head.geom_type != "LineString" for head in heads):
        raise ValueError("broken wheel trajectory")
    return heads


def _floor(heads, axis, length, width, wheelbase, step, base_height, datum=None):
    footprint, rear, chord = car_poses(
        axis, length=length, width=width, pivot_spacing=wheelbase, step=step
    )
    pivots = shapely.points(np.vstack((rear, rear + chord)))
    levels = []
    for edge in wheel_paths(axis):
        stations = shapely.line_locate_point(edge, pivots)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(edge, stations))
        if datum is None:
            heights = heads(xy)
            if not np.isfinite(heights).all():
                raise ValueError("unsupported vehicle pivot")
            lower = heads(
                xy, ceiling=heights - RAIL_SECTION_HEIGHT - RAIL_CONTACT_TOLERANCE_M
            )
            if np.isfinite(lower).any():
                raise ValueError("stacked tracks require a selected running level")
        else:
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


def body_clearance(world, axis, tram, heads):
    """Test the short tram module or inspection car in both directions."""
    length, width, wheelbase = (8, TRAM_BODY_WIDTH_M, 5) if tram else (12, 2.6, 8)
    poses = []
    for direction in (axis, axis.reverse()):
        floor = _floor(heads, direction, length, width, wheelbase, 0.25, 0.15)
        if not len(floor):
            raise ValueError("no complete vehicle pose")
        poses.append(floor)
    corners = np.concatenate(poses)
    triangles = corners[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 3)
    body = ClearanceCut(triangles, 3.55)
    return len(corners), sorted(
        material
        for material, (vertices, faces) in world.items()
        if body.intersects_surface(vertices, faces)
    )
