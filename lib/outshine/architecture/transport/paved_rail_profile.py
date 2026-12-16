"""Joint vertical fit for running rails and intersecting streets and paths."""

import numpy as np
import shapely
from scipy import sparse

from outshine.contracts import Mesh
from outshine.geometry.route_sections import profile_triangles

from .heights import _face_gradients, _gradient_weights
from .passage_pavement import triangle_weights
from .rail_parameters import MAXIMUM_GRADE_CHANGE
from .tram_rails import RAIL_HEAD_RISE_M
from .tram_routes import TRAM_GRADE_LIMIT

PAVEMENT_EDGE_BLEND_M = 3.0
MAXIMUM_WALK_GRADE = 0.08
MAXIMUM_STREET_GRADE = 0.085
MAXIMUM_BANK_GRADE = 0.55


def _rail_limits(station, sections, faces):
    count = len(station)
    run = np.diff(station)
    ids = faces // 2
    gradient = _gradient_weights(sections.reshape(-1, 2), faces)
    gains = np.linalg.norm(
        np.einsum("fij,fj->fi", gradient, ids - ids.min(axis=1)[:, None]), axis=1
    )
    grade = TRAM_GRADE_LIMIT / gains.reshape(-1, 2).max(axis=1)
    step = sparse.diags(
        (-np.ones(count - 1), np.ones(count - 1)), (0, 1), shape=(count - 1, count)
    )
    inverse = 1 / run
    change = sparse.diags(
        (inverse[:-1], -inverse[:-1] - inverse[1:], inverse[1:]),
        (0, 1, 2),
        shape=(count - 2, count),
    )
    bend = MAXIMUM_GRADE_CHANGE * (run[:-1] + run[1:]) / 2
    return sparse.vstack((step, -step, change, -change)), np.r_[
        grade, grade, bend, bend
    ]


def _pavement_gradients(patch, area, road, walk):
    xy, z, faces = patch.vertices[:, :2], patch.vertices[:, 2], patch.triangles
    centres = shapely.points(xy[faces].mean(axis=1))
    walk_faces = shapely.intersects(walk, centres)
    road_faces = shapely.intersects(road, centres)
    cap = np.where(
        walk_faces,
        MAXIMUM_WALK_GRADE,
        np.where(road_faces, MAXIMUM_STREET_GRADE, MAXIMUM_BANK_GRADE),
    )
    coeff = _gradient_weights(xy, faces)
    matrix = sparse.csr_matrix(
        (
            coeff.ravel(),
            (
                np.arange(coeff.shape[0] * coeff.shape[1]).repeat(3),
                np.broadcast_to(faces[:, None], coeff.shape).ravel(),
            ),
        ),
        shape=(coeff.shape[0] * coeff.shape[1], len(xy)),
    )
    seam = shapely.dwithin(centres, area.boundary, PAVEMENT_EDGE_BLEND_M)
    native = _face_gradients(xy, faces, z)
    cap[seam] = np.maximum(cap[seam], np.linalg.norm(native[seam], axis=1))
    return matrix, cap


def _crossing_contacts(sections, faces, patch, zone):
    xy = sections.reshape(-1, 2)
    patch_xy = patch.vertices[:, :2]
    wanted = np.flatnonzero(shapely.dwithin(shapely.points(patch_xy), zone, 2e-6))
    hits, parent = shapely.STRtree(shapely.polygons(xy[faces])).query(
        shapely.points(patch_xy[wanted]), "intersects"
    )
    selected, index = np.unique(hits, return_index=True)
    if len(selected) < 3:
        return None
    rows = wanted[selected]
    triangles = faces[parent[index]]
    weights = triangle_weights(xy[triangles], patch_xy[rows])
    rail = sparse.csr_matrix(
        (
            weights.ravel(),
            (np.arange(len(rows)).repeat(3), (triangles // 2).ravel()),
        ),
        shape=(len(rows), len(sections)),
    )
    paving = sparse.eye(len(patch_xy), format="csr")[rows]
    return sparse.hstack((rail, -paving)), np.full(len(rows), RAIL_HEAD_RISE_M)


def _bounded_heights(prior, weights, equality, fixed, limits, maximum, gradients, caps):
    import clarabel

    count = len(fixed)
    rows = np.arange(len(caps) * 3).reshape(-1, 3)[:, 1:].ravel()
    node_height = sparse.csr_matrix(
        (np.ones(len(rows)), (rows, np.arange(len(rows)))),
        shape=(3 * len(caps), len(rows)),
    )
    constraints = sparse.vstack(
        (equality, limits, -node_height @ gradients), format="csc"
    )
    radius = np.c_[caps, np.zeros((len(caps), 2))].ravel()
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.time_limit = 4.0
    result = clarabel.DefaultSolver(
        sparse.diags(weights, format="csc"),
        -weights * prior,
        constraints,
        np.r_[fixed, maximum, radius],
        [
            clarabel.ZeroConeT(count),
            clarabel.NonnegativeConeT(len(maximum)),
            *[clarabel.SecondOrderConeT(3)] * len(caps),
        ],
        settings,
    ).solve()
    if result.status not in (
        clarabel.SolverStatus.Solved,
        clarabel.SolverStatus.AlmostSolved,
    ):
        return None
    heights = np.asarray(result.x)
    if (
        not np.isfinite(heights).all()
        or np.max(abs(equality @ heights - fixed)) > 1e-6
        or np.max(limits @ heights - maximum) > 1e-6
        or np.max(np.linalg.norm((gradients @ heights).reshape(-1, 2), axis=1) - caps)
        > 1e-6
    ):
        return None
    return heights


def fit_paved_rail_profile(
    station, sections, prior, ends, minimum, patch, area, zone, road, walk
):
    count = len(station)
    faces = profile_triangles(count, width=2)
    contact = _crossing_contacts(sections, faces, patch, zone)
    if contact is None:
        return None
    rail, rail_cap = _rail_limits(station, sections, faces)
    paving, caps = _pavement_gradients(patch, area, road, walk)
    border = np.flatnonzero(
        shapely.dwithin(shapely.points(patch.vertices[:, :2]), area.boundary, 2e-6)
    )
    if not len(border):
        return None
    ids = np.r_[0, 1, count - 2, count - 1, count + border]
    identity = sparse.eye(count + len(patch.vertices), format="csr")
    equality = sparse.vstack((identity[ids], contact[0]))
    fixed = np.r_[ends, patch.vertices[border, 2], contact[1]]
    floors = np.flatnonzero(np.isfinite(minimum))
    limits = sparse.vstack(
        (
            sparse.hstack(
                (rail, sparse.csr_matrix((rail.shape[0], len(patch.vertices))))
            ),
            -identity[floors],
        )
    )
    gradients = sparse.hstack((sparse.csr_matrix((paving.shape[0], count)), paving))
    heights = _bounded_heights(
        np.r_[prior, patch.vertices[:, 2]],
        np.r_[np.full(count, 0.7), np.ones(len(patch.vertices))],
        equality,
        fixed,
        limits,
        np.r_[rail_cap, -minimum[floors]],
        gradients,
        caps,
    )
    if heights is None:
        return None
    road_surface = Mesh(np.c_[patch.vertices[:, :2], heights[count:]], patch.triangles)
    return heights[:count], road_surface
