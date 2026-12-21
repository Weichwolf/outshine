"""Sparse quadratic objective under existing shared whole-face cone constraints."""

import time

import numpy as np

from ..heights import _gradient_matrix


def _height_cost(faces, weights, smoothing):
    from scipy import sparse

    cost = sparse.diags(weights, format="csc")
    if smoothing is None:
        return cost
    xy, length = smoothing
    edges = np.unique(
        np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0
    )
    start, end = edges.T
    scale = length / np.linalg.norm(xy[end] - xy[start], axis=1)
    difference = sparse.coo_matrix(
        (
            np.column_stack((-scale, scale)).ravel(),
            (np.repeat(np.arange(len(edges)), 2), edges.ravel()),
        ),
        shape=(len(edges), len(weights)),
    ).tocsc()
    return cost + difference.T @ difference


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
    directed = np.einsum("fki,fij->fkj", frames, coefficients)
    # A strict axial limit |g| <= 1 is exactly two linear inequalities.
    # Softened fits keep their original three rows per face so each slack
    # still scales the corresponding cone radius.
    axial = (frames[:, 1] == 0).all(axis=1) & (excess_limits is None)
    n_axis = int(axial.sum())
    coupled = len(faces) - n_axis
    cone_rows = np.zeros((coupled, 3, 3))
    cone_rows[:, 1:] = -directed[~axial]
    blocks = [_gradient_matrix(faces[~axial], cone_rows, count)[:, :count]]
    cones = [clarabel.SecondOrderConeT(3) for _ in range(coupled)]
    if n_axis:
        axis = directed[axial, 0]
        bounds = np.stack((-axis, axis), axis=1)
        blocks.append(_gradient_matrix(faces[axial], bounds, count)[:, :count])
        cones.append(clarabel.NonnegativeConeT(2 * n_axis))
    contacts = sparse.csc_matrix(
        (np.ones(len(fixed)), (np.arange(len(fixed)), fixed)), shape=(len(fixed), count)
    )
    matrix = sparse.vstack((*blocks, contacts), format="csc")
    if n_axis:
        matrix.eliminate_zeros()
    rhs = np.r_[
        np.tile([1., 0., 0.], coupled), np.ones(2 * n_axis), np.asarray(fixed_heights) - centre,
    ]
    if len(fixed):
        cones.append(clarabel.ZeroConeT(len(fixed)))
    if len(fill_only):
        retained = sparse.csc_matrix(
            (-np.ones(len(fill_only)), (np.arange(len(fill_only)), fill_only)),
            shape=(len(fill_only), count),
        )
        matrix = sparse.vstack((matrix, retained)).tocsc()
        rhs = np.r_[rhs, centre - target[fill_only]]
        cones.append(clarabel.NonnegativeConeT(len(fill_only)))
    cost = _height_cost(faces, weights, smoothing)
    objective = -cost @ (target - centre)
    if bending is not None:
        cost = cost + bending.T @ bending
    if excess_limits is not None:
        softened = np.flatnonzero(excess_limits > 0)
        slack_count = len(softened)
        # Penalize the retained fraction of each prior violation.
        permitted_excess = excess_limits[softened]
        slack_columns = sparse.csc_matrix(
            (-permitted_excess, (3 * softened, np.arange(slack_count))),
            shape=(matrix.shape[0], slack_count),
        )
        matrix = sparse.hstack((matrix, slack_columns))
        identity = sparse.eye(slack_count, format="csc")
        bounds = sparse.vstack((-identity, identity))
        matrix = sparse.vstack(
            (
                matrix,
                sparse.hstack((sparse.csc_matrix((2 * slack_count, count)), bounds)),
            )
        ).tocsc()
        rhs = np.r_[rhs, np.zeros(slack_count), np.ones(slack_count)]
        if slack_count:
            cones.append(clarabel.NonnegativeConeT(2 * slack_count))
        cost = sparse.block_diag(
            (cost, sparse.csc_matrix((slack_count, slack_count))), format="csc"
        )
        objective = np.r_[objective, np.ones(slack_count)]
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.time_limit = budget.time_limit_s
    settings.max_iter = budget.max_iterations
    settings.max_threads = 1
    settings.tol_feas = settings.tol_gap_abs = settings.tol_gap_rel = 1e-9
    setup_ms = (time.perf_counter() - began) * 1000
    solver = clarabel.DefaultSolver(
        sparse.triu(cost, format="csc"),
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
