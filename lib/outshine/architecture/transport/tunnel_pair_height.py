"""Fit tunnel floors and their surface cover in one constrained solve."""

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from .grade_constraints import corridor_faces
from .heights import HeightBudget, _gradient_weights
from .passage_pavement import triangle_weights
from .tunnel_earthworks import CoverLift, _lift_matrix

EARTHWORK_GRADE = 0.16
PORTAL_GRADE_TOLERANCE = 0.02
SOLVE_TOLERANCE = 1e-6
BUDGET = HeightBudget()


def _sample_faces(index, xy, faces, points):
    point, face = index.query(shapely.points(points), "intersects")
    found, first = np.unique(point, return_index=True)
    if len(found) != len(points):
        return None
    triangles = faces[face[first]]
    return triangles, triangle_weights(xy[triangles], points)


def _portal_rows(section, index, vertices, faces, eligible, offset, ncolumns):
    pavement = section.pavement
    points = pavement.points.reshape(len(section.station), -1, 2)
    neighbours = points[[0, 1, -2, -1]][:, [0, -1]].mean(axis=1)
    end = neighbours[[0, 3]]
    orientation = np.array([-1.0, 1.0])
    ds = np.diff(section.station)[[0, -1]]
    tangent = neighbours[[1, 3]] - neighbours[[0, 2]]
    outward = end + tangent / ds[:, None] * orientation[:, None]
    cross_sections = points[[0, -1]].reshape(-1, 2)
    sample = _sample_faces(
        index, vertices[:, :2], faces, np.vstack((cross_sections, end, outward))
    )
    if sample is None:
        return None
    triangles, weights = sample
    ground = _lift_matrix(triangles, weights, eligible)
    baseline = (vertices[triangles, 2] * weights).sum(axis=1)
    size = len(cross_sections)
    end_indices = np.repeat([0, len(points) - 1], points.shape[1])
    contact = sparse.csr_matrix(
        (np.ones(size), (np.arange(size), offset + end_indices)),
        shape=(size, ncolumns),
    )
    existing_crossfall = pavement.offsets.reshape(points.shape[:2])[[0, -1]].ravel()
    pins = sparse.hstack((contact, -ground[:size]), format="csr")
    pin_values = baseline[:size] - existing_crossfall

    inward_indices = offset + np.array([0, 1, len(points) - 2, len(points) - 1])
    slope = sparse.csr_matrix(
        (np.c_[-1 / ds, 1 / ds].ravel(), ([0, 0, 1, 1], inward_indices)),
        shape=(2, ncolumns),
    )
    ground_slope = (ground[-2:] - ground[-4:-2]).multiply(orientation[:, None])
    transition = sparse.hstack((slope, -ground_slope), format="csr")
    prior_slope = (baseline[-2:] - baseline[-4:-2]) * orientation
    return pins, pin_values, transition, prior_slope


def _surface_limits(index, vertices, faces, eligible, roads):
    coefficients = _gradient_weights(vertices[:, :2], faces)
    active = np.flatnonzero(eligible[faces].any(axis=1))
    xy_gradient = _lift_matrix(
        np.repeat(faces[active], 2, axis=0),
        coefficients[active].reshape(-1, 3),
        eligible,
    )
    tables = [xy_gradient, -xy_gradient]
    upper = [np.full(4 * len(active), EARTHWORK_GRADE / np.sqrt(2))]
    if roads:
        line, width, grade, crossfall = zip(*roads, strict=True)
        face, direction, source = corridor_faces(index, line, width)
        moved = eligible[faces[face]].any(axis=1)
        face, direction, source = face[moved], direction[moved], source[moved]
        side = direction[:, [1, 0]] * [-1, 1]
        for axis, cap in ((direction, grade), (side, crossfall)):
            weights = np.einsum("fi,fij->fj", axis, coefficients[face])
            before = (weights * vertices[faces[face], 2]).sum(axis=1)
            limits = np.maximum(abs(before), np.asarray(cap)[source])
            slope = _lift_matrix(faces[face], weights, eligible)
            tables.extend((slope, -slope))
            upper.extend((limits - before, limits + before))
    return sparse.vstack(tables, format="csr"), np.concatenate(upper)


def fit_shared_terrain(
    sections,
    systems,
    index,
    vertices,
    faces,
    frozen,
    roads,
    *,
    allow_minimum=True,
    conform_portals=True,
):
    xy = vertices[:, :2]
    packed = shapely.union_all([section.footprint for section in sections])
    preferred, minimum = (systems[0][2][-1][1], systems[0][2][-1][0])
    distance = 1.5 * preferred / EARTHWORK_GRADE
    diagonal = np.linalg.norm(xy[faces[:, 0]] - xy[faces[:, 2]], axis=1).max()
    points = shapely.points(xy)
    eligible = shapely.dwithin(points, packed, distance)
    eligible &= ~shapely.dwithin(points, frozen, diagonal)
    free = int(eligible.sum())
    if free == 0 or free > BUDGET.max_vertices:
        return None
    lower = sparse.block_diag([system[0] for system in systems], format="csr")
    columns = lower.shape[1]
    offsets = np.r_[0, np.cumsum([system[0].shape[1] for system in systems])]
    cover_rows, pins, pin_values, seams, seam_values = [], [], [], [], []
    for i, (section, (matrix, _, _, cover)) in enumerate(
        zip(sections, systems, strict=True)
    ):
        overlay = section.overlap
        change = _lift_matrix(
            overlay.vertices[cover], -overlay.terrain_weights[cover], eligible
        )
        cover_rows.append(
            sparse.vstack(
                (sparse.csr_matrix((matrix.shape[0] - change.shape[0], free)), change)
            )
        )
        if conform_portals:
            contact = _portal_rows(
                section, index, vertices, faces, eligible, offsets[i], columns
            )
            if contact is None:
                return None
            eq, eq_rhs, seam, seam_rhs = contact
            pins.append(eq)
            pin_values.append(eq_rhs)
            seams.extend((seam, -seam))
            seam_values.extend(
                (seam_rhs + PORTAL_GRADE_TOLERANCE, -seam_rhs + PORTAL_GRADE_TOLERANCE)
            )
    surface, upper = _surface_limits(index, vertices, faces, eligible, roads)
    upper_rows = sparse.hstack((sparse.csr_matrix((len(upper), columns)), surface))
    terrain = sparse.vstack(cover_rows, format="csr")
    constraints = sparse.vstack(
        (sparse.hstack((lower, terrain)), upper_rows, *seams), format="csr"
    )
    if constraints.shape[0] > BUDGET.max_faces:
        return None
    rhs = np.concatenate([*(system[1] for system in systems), upper, *seam_values])
    equality = sparse.vstack(pins, format="csr") if pins else None
    known = np.concatenate(pin_values) if pins else None

    def signed(matrix):
        return sparse.hstack((matrix, -matrix[:, -free:]), format="csc")

    constraints = signed(constraints)
    if equality is not None:
        equality = signed(equality)
    cost = np.ones(columns + 2 * free)
    limits = [bound for system in systems for bound in system[2]]
    for section, offset in zip(sections, offsets[:-1], strict=True):
        n = len(section.station)
        cost[offset : offset + n] = 0.0
        cost[offset + n : offset + 2 * n] = 0.01
        cost[offset + 2 * n] = 0.0
    for clearance in (preferred, minimum) if allow_minimum else (preferred,):
        for i in offsets[1:] - 1:
            limits[i] = clearance, clearance
        fit = linprog(
            cost,
            A_ub=constraints,
            b_ub=rhs,
            A_eq=equality,
            b_eq=known,
            bounds=[*limits, *([(0.0, minimum)] * (2 * free))],
            method="highs",
            options={"time_limit": BUDGET.time_limit_s},
        )
        if not fit.success:
            continue
        if (
            not np.all(np.isfinite(fit.x))
            or np.max(constraints @ fit.x - rhs) > SOLVE_TOLERANCE
            or (
                equality is not None
                and np.max(abs(equality @ fit.x - known)) > SOLVE_TOLERANCE
            )
        ):
            continue
        delta = fit.x[columns : columns + free] - fit.x[columns + free :]
        indices = np.flatnonzero(eligible)
        moved = np.abs(delta) > 1e-9
        floors = tuple(
            fit.x[offset : offset + len(section.station)]
            for section, offset in zip(sections, offsets[:-1], strict=True)
        )
        return floors, clearance, CoverLift(indices[moved], delta[moved])
    return None
