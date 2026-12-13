"""Estimate a shared ground datum beneath steep street and tram corridors."""

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt
from scipy.sparse import eye, vstack
from scipy.sparse.linalg import spsolve

from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import axes

from .grade_constraints import ROAD_CROSSFALL_LIMIT, corridor_faces
from .heights import _gradient_matrix, _gradient_weights
from .road_grades import GRADE_SUPPORT_M, SHOULDER_GRADE
from .tram_grades import TRAM_CROSSLEVEL_M
from .tram_rails import RAIL_HEAD_SPACING_M
from .tram_routes import TRAM_BED_WIDTH_M


def street_datum(vertices, quads, tracks, carriageways, water):
    """Reduce excessive transverse DEM relief before placing fixed contacts."""
    if not tracks or not carriageways:
        return vertices
    xy, z = vertices[:, :2], vertices[:, 2]
    faces = terrain_triangles(quads)
    index = shapely.STRtree(shapely.polygons(xy[faces]))
    hit, bearing, _ = corridor_faces(index, tracks, TRAM_BED_WIDTH_M)
    weights = _gradient_weights(xy, faces)
    slopes = np.einsum("fij,fj->fi", weights[hit], z[faces[hit]])
    crossfall = abs(np.sum(slopes * bearing[:, ::-1] * [1, -1], axis=1))
    severe = hit[crossfall > SHOULDER_GRADE]
    if not len(severe):
        return vertices

    east, north = axes(vertices)
    spacing = (north[1] - north[0], east[1] - east[0])

    def distance_to(selected):
        outside = np.ones(len(z), dtype=bool)
        outside[faces[selected]] = False
        return distance_transform_edt(
            outside.reshape(len(north), len(east)), sampling=spacing
        ).ravel()

    lines, widths, _ = zip(*carriageways, strict=True)
    roads, heading, _ = corridor_faces(index, lines, widths)
    distance = distance_to(severe)
    streets = roads[distance[faces[roads]].max(axis=1) < GRADE_SUPPORT_M]
    if not len(streets):
        return vertices
    severe = severe[distance_to(streets)[faces[severe]].min(axis=1) < GRADE_SUPPORT_M]
    distance = distance_to(np.union1d(severe, streets))
    reach = 2 * GRADE_SUPPORT_M
    free = (distance < 4 * reach) & ((xy > xy.min(0)) & (xy < xy.max(0))).all(1)
    if water:
        free[faces[index.query(water, "intersects")[1]]] = False
    if not free.any():
        return vertices

    # Screened Poisson fit. Ease the slope penalty into the surrounding
    # terrain so the removed relief does not become a cliff at the kerb.
    active = free[faces].any(axis=1)
    local = faces[active]
    gradient = _gradient_matrix(local, weights[active], len(z))[:, : len(z)]
    offset = distance[local]
    bank = np.clip(2 - offset.mean(axis=1) / (2 * reach), 0, 1)
    street = (
        np.clip(1 - (offset.max(axis=1) - max(spacing)) / GRADE_SUPPORT_M, 0, 1) ** 2
    )
    strength = reach * np.hypot(bank, street * SHOULDER_GRADE / ROAD_CROSSFALL_LIMIT)
    rows = [gradient.multiply(strength.repeat(2)[:, None])]
    # Keep the runout from transferring the removed crossfall to adjacent lanes.
    for ids, direction, limit in (
        (roads, heading, ROAD_CROSSFALL_LIMIT),
        (hit, bearing, TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M),
    ):
        taper = np.maximum(0, 1 - distance[faces[ids]].mean(axis=1) / (4 * reach)) ** 2
        side = direction[:, ::-1] * [1, -1]
        coefficients = np.einsum("ij,ijk->ik", side, weights[ids])
        scale = reach * SHOULDER_GRADE / limit
        rows.append(
            _gradient_matrix(
                faces[ids], (coefficients * (scale * taper[:, None]))[:, None], len(z)
            )[:, : len(z)]
        )
    weighted = vstack(rows, format="csc")
    edit = weighted[:, free]
    cost = eye(free.sum(), format="csc") + edit.T @ edit
    result = vertices.copy()
    result[free, 2] += spsolve(cost, -edit.T @ (weighted @ (z - z.mean())))
    return result
