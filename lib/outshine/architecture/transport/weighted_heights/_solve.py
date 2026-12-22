"""Sparse quadratic objective under existing shared whole-face cone constraints."""

import time

import numpy as np


def _height_cost(faces, weights, smoothing):
    from scipy import sparse

    count = len(weights)
    offsets = np.arange(count + 1, dtype=np.int32)
    cost = sparse.csc_matrix((weights, offsets[:-1], offsets), shape=(count, count))
    if smoothing is None:
        return cost
    xy, length = smoothing
    # Sort one key per undirected edge, including repeated directional faces.
    corners = np.asarray(faces, dtype=np.int64)
    peers = corners[:, [1, 2, 0]]
    keys = np.minimum(corners, peers) * len(weights) + np.maximum(corners, peers)
    start, end = np.divmod(np.unique(keys), len(weights))
    scale = length / np.linalg.norm(xy[end] - xy[start], axis=1)
    difference = sparse.coo_matrix(
        (
            np.column_stack((-scale, scale)).ravel(),
            (np.repeat(np.arange(len(start)), 2), np.column_stack((start, end)).ravel()),
        ),
        shape=(len(start), len(weights)),
    ).tocsc()
    return cost + difference.T @ difference


def _constraints(faces, frames, coefficients, fixed, fixed_heights, fill_only, target, centre, excess_limits):
    import clarabel
    from scipy import sparse

    count = len(target)
    directed = np.einsum("fki,fij->fkj", frames, coefficients)
    # A strict axial limit |g| <= 1 is exactly two linear inequalities.
    # Softened fits keep their original three rows per face so each slack
    # still scales the corresponding cone radius.
    axial = (frames[:, 1] == 0).all(axis=1) & (excess_limits is None)
    n_axis = int(axial.sum())
    coupled = len(faces) - n_axis
    cone_end = 3 * coupled

    # Assemble the constraints in their final row order. Each face row
    # references three heights, while each contact references just one.
    softened = np.flatnonzero(excess_limits > 0) if excess_limits is not None else np.empty(0, dtype=int)
    slack_count = len(softened)
    grade_rows = cone_end + 2 * n_axis
    contact_end = grade_rows + len(fixed)
    bound_start = contact_end + len(fill_only)
    columns = np.empty((grade_rows, 3), dtype=np.intp)
    columns[:cone_end].reshape(-1, 3, 3)[:] = faces[~axial, None, :]
    gradients = np.zeros((grade_rows, 3))
    gradients[:cone_end].reshape(-1, 3, 3)[:, 1:] = -directed[~axial]
    cones = [clarabel.SecondOrderConeT(3) for _ in range(coupled)]
    if n_axis:
        columns[cone_end:].reshape(-1, 2, 3)[:] = faces[axial, None, :]
        axis = directed[axial, 0]
        gradients[cone_end::2] = -axis
        gradients[cone_end + 1::2] = axis
        cones.append(clarabel.NonnegativeConeT(2 * n_axis))
    if len(fixed):
        cones.append(clarabel.ZeroConeT(len(fixed)))
    if len(fill_only):
        cones.append(clarabel.NonnegativeConeT(len(fill_only)))
    if slack_count:
        cones.append(clarabel.NonnegativeConeT(2 * slack_count))

    contacts = np.arange(grade_rows, bound_start)
    fill_only = np.asarray(fill_only, dtype=np.intp)
    values = np.ones(len(contacts))
    values[len(fixed):] = -1
    row = [np.repeat(np.arange(grade_rows), 3), contacts]
    col = [columns.ravel(), np.asarray(fixed, dtype=np.intp), fill_only]
    data = [gradients.ravel(), values]
    rhs = np.ones(bound_start + 2 * slack_count)
    rhs[:cone_end].reshape(-1, 3)[:, 1:] = 0
    rhs[grade_rows:contact_end] = np.asarray(fixed_heights) - centre
    rhs[contact_end:bound_start] = centre - target[fill_only]
    if slack_count:
        # Slack columns touch only their own cone radius and two bound rows.
        row.extend((3 * softened, np.arange(bound_start, len(rhs))))
        col.append(np.tile(np.arange(count, count + slack_count), 3))
        data.extend((-excess_limits[softened], -np.ones(slack_count), np.ones(slack_count)))
        rhs[bound_start:bound_start + slack_count] = 0
    matrix = sparse.csc_matrix(
        (np.concatenate(data), (np.concatenate(row), np.concatenate(col))),
        shape=(len(rhs), count + slack_count),
    )
    if n_axis:
        matrix.eliminate_zeros()
    return matrix, rhs, cones, slack_count


def solve(
    faces,
    target,
    frames,
    coefficients,
    fixed,
    fixed_heights,
    weights,
    budget,
    *,
    excess_limits=None,
    smoothing=None,
    fill_only=(),
    bending=None,
):
    import clarabel
    from scipy import sparse

    began = time.perf_counter()
    count = len(target)
    centre = float(np.median(target))
    matrix, rhs, cones, slack_count = _constraints(
        faces, frames, coefficients, fixed, fixed_heights, fill_only, target, centre, excess_limits,
    )
    cost = _height_cost(faces, weights, smoothing)
    objective = -cost @ (target - centre)
    if bending is not None:
        cost = cost + bending.T @ bending
    if slack_count:
        cost.resize((count + slack_count, count + slack_count))
        objective = np.r_[objective, np.ones(slack_count)]
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.time_limit = budget.time_limit_s
    settings.max_iter = budget.max_iterations
    settings.max_threads = 1
    settings.tol_feas = settings.tol_gap_abs = settings.tol_gap_rel = 1e-9
    setup_ms = (time.perf_counter() - began) * 1000
    solver = clarabel.DefaultSolver(
        cost if bending is None and smoothing is None else sparse.triu(cost, format="csc"),
        objective,
        matrix,
        rhs,
        cones,
        settings,
    )
    result = solver.solve()
    heights = None if result.x is None else np.asarray(result.x[:count]) + centre
    return heights, {
        "solver_status": str(result.status),
        "iterations": result.iterations,
        "setup_ms": setup_ms,
        "solver_ms": result.solve_time * 1000,
        "matrix_shape": list(matrix.shape),
        "matrix_nonzeros": matrix.nnz,
        "hessian_nonzeros": cost.nnz,
        "objective": "weighted vertex and surface bending least squares"
        if bending is not None
        else (
            "weighted vertex least squares"
            if smoothing is None
            else "weighted vertex and displacement-gradient least squares"
        ),
    }
