"""Bind a station stair to paving owned by the fitted boarding surface."""

from dataclasses import replace
from typing import NamedTuple

import numpy as np
import shapely

from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.contracts import Mesh
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .platform_underpass import WALK_WIDTH_M
from .surface_platforms import PlatformLanding

HALF = WALK_WIDTH_M / 2
TOL = CONTACT_TOLERANCE_M


def platform_faces(v, f, ids, sites):
    # Projected footprints can include other storeys. A platform owns
    # a face only when all three corners lie on its fitted surface.
    cells = v[f[ids]]
    panels = shapely.polygons(cells[:, :, :2])
    owned = np.zeros(len(ids), dtype=bool)
    for site in sites:
        inside = shapely.covers(site.footprint.buffer(TOL), panels)
        if inside.any():
            levels = site.heights(cells[inside].reshape(-1, 3)).reshape(-1, 3)
            owned[inside] |= np.all(abs(levels - cells[inside, :, 2]) <= TOL, axis=1)
    return ids[owned]


class LandingPatch(NamedTuple):
    footprint: shapely.Polygon
    knots: np.ndarray
    points: np.ndarray
    approach: shapely.LineString


def landing_patch(stair):
    # Level the entire stair edge. Blend back to the original plane beyond
    # the approach and to either side, keeping the outer seam unchanged.
    low, high = stair.ports
    origin = np.asarray(high.point)
    u = origin - low.point
    u /= np.linalg.norm(u)
    frame = np.stack([u, u[::-1] * [-1, 1]])

    def world(xy):
        return xy @ frame + origin

    run = 1.15
    margin = 0.75
    width = HALF + 0.5
    outline = shapely.box(-margin, -width, run, width).difference(
        shapely.box(-1, -HALF, 0, HALF)
    )
    knots = np.stack(
        np.meshgrid([-margin, 0, 0.65, run], [-width, -HALF, HALF, width]), axis=-1
    ).reshape(-1, 2)
    patch = shapely.transform(outline, world)
    approach = shapely.LineString([origin, origin + u * run])
    return LandingPatch(patch, knots, world(knots), approach)


def seat_stair(platform, stair, paving):
    high = stair.ports[-1]
    patch, knots, points, approach = landing_patch(stair)
    if not platform.footprint.covers(patch):
        return
    v, f = paving
    xyz = v[f[scan_window_faces(v, f, patch.bounds)]]
    if not len(xyz):
        return
    floor = WallGround.from_triangles(xyz)
    if not shapely.union_all(floor.index.geometries).buffer(TOL).covers(patch):
        return
    # Four rows span both shoulders and the central walking strip.
    # Leave the first central cell open for the top tread.
    cells = []
    for a in (0, 1, 2, 5, 6, 8, 9, 10):
        cells.extend([[a, a + 1, a + 5], [a, a + 5, a + 4]])
    levels = floor.heights(points)
    if not np.isfinite(levels).all():
        return
    levels[[5, 9]] = high.elevation
    z = levels[[6, 10]]
    levels[[6, 10]] = z.mean() + np.clip(z - z.mean(), -0.010 * HALF, 0.010 * HALF)
    triangles = np.array(cells)
    gradients = _face_gradients(knots, triangles, levels)
    if (
        np.max(np.linalg.norm(gradients, axis=1)) > 0.08
        or np.max(abs(gradients[[6, 7], 1])) > 0.02
    ):
        return
    patch_points = np.c_[points, levels]
    seam = shapely.LineString(points[[4, 0, 3, 15, 12, 8]])
    step = pavement_seam_step(
        Mesh(xyz.reshape(-1, 3), np.arange(xyz.size // 3).reshape(-1, 3)),
        Mesh(patch_points, triangles),
        seam,
    )
    if step is None or step > TOL:
        return
    fitted = WallGround.from_triangles(patch_points[triangles])
    landing = PlatformLanding(
        high.edge, high.elevation, knots[:, 0].max(), approach, seated=True
    )
    revised = replace(
        platform,
        footprint=platform.footprint.difference(stair.footprint),
        landings=(*platform.landings, landing),
        walk_surfaces=(*platform.walk_surfaces, fitted),
    )
    return revised, replace_terrain_patch(
        v,
        f,
        patch_points,
        triangles,
        footprint=patch.union(stair.footprint, grid_size=1e-6),
    )


def replace_paving(f, ids, pavement):
    """Preserve every unrelated face index in the packed scene."""
    points, faces = pavement
    if len(faces) < len(ids):
        return None
    remaining = f.copy()
    remaining[ids] = faces[: len(ids)]
    return points, np.vstack([remaining, faces[len(ids) :]])


def seat_transfer(route, paving, ground):
    """Test the proposed step contacts in isolation without cutting the site."""
    transfer = route.transfers[-1].transfer
    if transfer is None or paving is None or not len(paving[1]):
        return None
    stair = transfer.stair
    patch = landing_patch(stair).footprint
    v, f = paving
    area = patch.union(stair.footprint).union(transfer.landing)
    ids = scan_window_faces(v, f, area.bounds)
    for part in ground:
        start, stop, _ = part.indices(len(f))
        ids = ids[(ids < start) | (ids >= stop)]
    ids = platform_faces(v, f, ids, (route.platform,))
    if not len(ids):
        return None
    seat = seat_stair(route.platform, stair, (v, f[ids]))
    if seat is None:
        return None
    revised, pavement = seat
    return revised, ids, pavement
