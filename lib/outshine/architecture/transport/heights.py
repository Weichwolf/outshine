"""Bounded anisotropic height fitting on a camera-independent shared surface."""

import time
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType

import numpy as np

from outshine.contracts import Mesh

GRADE_NORMALIZED_TOLERANCE = 1e-7
fit_timeout = ContextVar("fit_timeout", default=None)


def record_fit_timeout():
    if fit_timeout.get() is not None:
        fit_timeout.set(True)


def grade_linprog(*args, **kwargs):
    """Do not persist a fallback selected after a limited linear solve."""
    from scipy.optimize import linprog

    result = linprog(*args, **kwargs)
    if result.status == 1:
        record_fit_timeout()
    return result


@dataclass(frozen=True, slots=True)
class HeightBudget:
    """Input and iteration caps always apply. Use positive infinity for untimed solves."""

    time_limit_s: float = 8.0
    max_iterations: int = 100
    max_vertices: int = 65536
    max_faces: int = 65536

    def __post_init__(self):
        if not self.time_limit_s >= 0:
            raise ValueError("nonnegative solver time required")
        if any(
            type(value) is not int or value <= 0
            for value in (self.max_iterations, self.max_vertices, self.max_faces)
        ):
            raise ValueError("positive integer height-work caps required")


@dataclass(frozen=True, slots=True)
class HeightFit:
    mesh: Mesh | None
    report: Mapping[str, object]

    def __post_init__(self):
        object.__setattr__(self, "report", MappingProxyType(dict(self.report)))


def _gradient_weights(xy, faces):
    p = xy[faces]
    u, v = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    if np.any(det == 0):
        raise ValueError("height fit needs nondegenerate projected faces")
    return (
        np.stack(
            (
                np.c_[u[:, 1] - v[:, 1], v[:, 1], -u[:, 1]],
                np.c_[v[:, 0] - u[:, 0], -v[:, 0], u[:, 0]],
            ),
            axis=1,
        )
        / det[:, None, None]
    )


def harmonic_interior(xy, faces, heights, boundary):
    """Minimize integrated squared grade inside a triangulated, fixed rim."""
    from scipy import sparse
    from scipy.sparse.linalg import spsolve

    free = ~boundary
    if not free.any():
        return heights
    weights = _gradient_weights(xy, faces)
    u, v = (xy[faces[:, i]] - xy[faces[:, 0]] for i in (1, 2))
    area = abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
    local = np.einsum("fki,fkj,f->fij", weights, weights, area)
    rows = np.repeat(faces, 3, axis=1)
    columns = np.tile(faces, (1, 3))
    matrix = sparse.csr_matrix(
        (local.ravel(), (rows.ravel(), columns.ravel())), shape=(len(xy), len(xy))
    )[free]
    result = heights.copy()
    result[free] = spsolve(matrix[:, free], -(matrix[:, boundary] @ heights[boundary]))
    return result


def _face_gradients(xy, faces, heights):
    z = heights[faces]
    z = z - z[:, :1]
    return np.einsum("fij,fj->fi", _gradient_weights(xy, faces), z)


def _keep_tightest_rows(matrix, bounds, rows, keep):
    sizes = np.diff(matrix.indptr)[rows]
    empty = rows[sizes == 0]
    keep[empty[bounds[empty] >= 0]] = False
    for size in np.unique(sizes[sizes > 0]):
        same_size = rows[sizes == size]
        positions = matrix.indptr[same_size, None] + np.arange(size)
        indices, values = matrix.indices[positions], matrix.data[positions]
        order = np.lexsort((bounds[same_size], *values.T, *indices.T))
        previous, current = order[:-1], order[1:]
        duplicates = np.all(indices[current] == indices[previous], axis=1) & np.all(
            values[current] == values[previous], axis=1
        )
        keep[same_size[current[duplicates]]] = False


def pack_height_constraints(matrix, bounds, cones):
    """Keep the tightest identical half-space and retain whole coupled cones."""
    from clarabel import NonnegativeConeT

    rows = matrix.tocsr(copy=True)
    rows.sum_duplicates()
    rows.eliminate_zeros()
    rows.sort_indices()
    keep = np.ones(len(bounds), dtype=bool)
    start, packed = 0, []
    for cone in cones:
        end = start + cone.dim
        if isinstance(cone, NonnegativeConeT):
            _keep_tightest_rows(rows, bounds, np.arange(start, end), keep)
            if count := int(np.count_nonzero(keep[start:end])):
                packed.append(NonnegativeConeT(count))
        else:
            packed.append(cone)
        start = end
    return rows[keep].tocsc(), bounds[keep], packed


def solve_profile_heights(
    matrix,
    bounds,
    cones,
    initial,
    validate,
    deadline,
    objective,
    *,
    prefer_objective=False,
):
    import clarabel
    from scipy.sparse import csc_matrix

    baseline = initial if validate(initial) else None
    if baseline is not None and objective is None:
        return baseline
    matrix, bounds, cones = pack_height_constraints(matrix, bounds, cones)
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.tol_feas = 1e-9

    def fit(cost, linear):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        settings.time_limit = remaining
        result = clarabel.DefaultSolver(cost, linear, matrix, bounds, cones, settings)
        heights = np.asarray(result.solve().x)
        if (
            heights.shape == initial.shape
            and np.isfinite(heights).all()
            and validate(heights)
        ):
            return heights
        return None

    if prefer_objective:
        fitted = fit(*objective)
        return baseline if fitted is None else fitted
    if baseline is None:
        baseline = fit(csc_matrix((len(initial), len(initial))), np.zeros(len(initial)))
    if baseline is None or objective is None:
        return baseline
    cost, linear = objective
    fitted = fit(cost, linear)
    return baseline if fitted is None else fitted


def _error_rows(target):
    from scipy import sparse

    count = len(target)
    matrix = sparse.eye(count, format="csc")
    bound = sparse.csc_matrix(-np.ones((count, 1)))
    return sparse.vstack(
        (sparse.hstack((matrix, bound)), sparse.hstack((-matrix, bound)))
    ).tocsc(), np.r_[target, -target]


def _gradient_matrix(faces, coefficients, count):
    from scipy import sparse

    rows = np.repeat(np.arange(coefficients.shape[0] * coefficients.shape[1]), 3)
    columns = np.broadcast_to(faces[:, None, :], coefficients.shape).ravel()
    return sparse.csc_matrix(
        (coefficients.ravel(), (rows, columns)),
        shape=(coefficients.shape[0] * coefficients.shape[1], count + 1),
    )


def surface_bends(
    xy, faces, centres, coefficients, *, weight=1.0, match_boundary=False
):
    from scipy.sparse import vstack

    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    order = np.lexsort(edges.T[::-1])
    edges = edges[order]
    adjacent = np.all(edges[1:] == edges[:-1], axis=1)
    shared = np.flatnonzero(adjacent)
    first, second = order[shared] // 3, order[shared + 1] // 3
    edge = xy[edges[shared, 1]] - xy[edges[shared, 0]]
    lengths = np.linalg.norm(edge, axis=1)
    normal = edge[:, ::-1] * [-1, 1] / lengths[:, None]
    gradient = _gradient_matrix(faces, coefficients, len(xy))[:, : len(xy)].tocsr()
    delta = (gradient[2 * first] - gradient[2 * second]).multiply(normal[:, :1])
    delta += (gradient[2 * first + 1] - gradient[2 * second + 1]).multiply(
        normal[:, 1:]
    )
    dual = np.maximum(0.25, np.linalg.norm(centres[first] - centres[second], axis=1))
    interior = delta.multiply(np.sqrt(weight * lengths / dual)[:, None])
    if not match_boundary or not len(edges):
        return interior.tocsc()
    outline = np.flatnonzero(~(np.r_[adjacent, False] | np.r_[False, adjacent]))
    outside = xy[edges[outline]]
    edge = outside[:, 1] - outside[:, 0]
    length = np.linalg.norm(edge, axis=1)
    normal = edge[:, ::-1] * [-1, 1] / length[:, None]
    face = order[outline] // 3
    slope = gradient[2 * face].multiply(normal[:, :1])
    slope += gradient[2 * face + 1].multiply(normal[:, 1:])
    offset = centres[face] - outside.mean(axis=1)
    reach = np.maximum(0.25, abs(np.einsum("ij,ij->i", offset, normal)))
    return vstack(
        (interior, slope.multiply(np.sqrt(weight * length / reach)[:, None])),
        format="csc",
    )


def fit_height_adjustment(
    heights, constraints, limits, cost, free, linear, budget, *, precision=1e-9
):
    import clarabel
    from scipy import sparse

    tolerance = 1e-7
    local = constraints[:, free].tocsr()
    active = np.diff(local.indptr) > 0
    residual = limits - constraints @ heights
    if not active.any() or np.min(residual[~active], initial=0) < -tolerance:
        return None
    matrix = local[active].tocsc()
    scale = 1 / np.maximum(abs(matrix).max(axis=1).toarray().ravel(), 1)
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.max_iter = budget.max_iterations
    settings.time_limit = budget.time_limit_s
    settings.tol_feas = precision
    settings.tol_gap_abs = 10 * precision
    result = clarabel.DefaultSolver(
        sparse.triu(cost[free][:, free], format="csc"),
        linear,
        matrix.multiply(scale[:, None]).tocsc(),
        residual[active] * scale,
        [clarabel.NonnegativeConeT(matrix.shape[0])],
        settings,
    ).solve()
    if str(result.status) == "MaxTime":
        record_fit_timeout()
    delta = np.asarray(result.x)
    if delta.shape != free.shape or not np.isfinite(delta).all():
        return None
    fitted = heights.copy()
    fitted[free] += delta
    return fitted if np.max(constraints @ fitted - limits) <= tolerance else None


def _conic_fit(
    xy,
    faces,
    target,
    frames,
    seconds,
    iterations,
    pins,
    ranges,
    ceiling,
    area_weighted,
    bend_weight,
    preferred_ceiling,
    *,
    balance,
):
    import clarabel
    from scipy import sparse

    began = time.perf_counter()
    datum = float(np.median(target))
    shifted = target - datum
    count = len(target) + int(not area_weighted)
    gradients = _gradient_weights(xy, faces)
    coefficients = np.einsum("fki,fij->fkj", frames, gradients)
    cone_coefficients = np.concatenate(
        (np.zeros((len(faces), 1, 3)), -coefficients), axis=1
    )
    # Balance the two sides of each cone on thin triangles from polygon cuts.
    tolerance = 1e-9
    cone_scale = np.sqrt(np.maximum(abs(coefficients).max(axis=(1, 2)), 1.0))
    # Unscaling a residual must not amplify solver tolerance beyond the grade check.
    cone_scale = np.minimum(cone_scale, GRADE_NORMALIZED_TOLERANCE / tolerance)
    if not balance:
        cone_scale.fill(1.0)
    cone_coefficients /= cone_scale[:, None, None]
    matrix = _gradient_matrix(faces, cone_coefficients, len(target))[:, :count]
    right = np.c_[1.0 / cone_scale, np.zeros((len(faces), 2))].ravel()
    cones = [clarabel.SecondOrderConeT(3) for _ in faces]
    blocks, rhs = [matrix], [right]
    if area_weighted:
        corners = xy[faces]
        areas = abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6.0
        weights = np.bincount(faces.ravel(), np.repeat(areas, 3), minlength=count)
        mean_area = weights.mean()
        quadratic = sparse.diags(weights / mean_area, format="csc")
        if bend_weight:
            bending = surface_bends(
                xy,
                faces,
                corners.mean(axis=1),
                gradients,
                weight=bend_weight / mean_area,
            )
            quadratic += bending.T @ bending
        objective = -quadratic @ shifted
    else:
        error, bounds = _error_rows(shifted)
        blocks.insert(0, error)
        rhs.insert(0, bounds)
        cones.insert(0, clarabel.NonnegativeConeT(len(bounds)))
        quadratic = sparse.csc_matrix((count, count))
        objective = np.r_[np.zeros(len(target)), 1.0]
    if ranges:
        indices, heights = zip(*ranges.items())
        selectors = sparse.csc_matrix(
            (np.ones(len(indices)), (np.arange(len(indices)), indices)),
            shape=(len(indices), count),
        )
        spans = np.asarray(heights) - datum
        blocks.append(sparse.vstack((-selectors, selectors)))
        rhs.append(np.r_[-spans[:, 0], spans[:, 1]])
        cones.append(clarabel.NonnegativeConeT(2 * len(indices)))
    if ceiling is not None:
        rows, bounds = ceiling
        if not area_weighted:
            rows = sparse.hstack((rows, sparse.csc_matrix((len(bounds), 1))))
        scale = 1 / np.maximum(abs(rows).max(axis=1).toarray().ravel(), 1)
        blocks.append(rows.multiply(scale[:, None]))
        rhs.append((bounds - datum * np.asarray(rows.sum(axis=1)).ravel()) * scale)
        cones.append(clarabel.NonnegativeConeT(len(bounds)))
    matrix = sparse.vstack(blocks).tocsc()
    right = np.concatenate(rhs)
    if preferred_ceiling is not None:
        # One nonnegative slack per soft row, in addition to the hard ceilings.
        threshold, costs = preferred_ceiling
        active = bounds > threshold
        soft = rows[active]
        size = soft.shape[0]
        identity = sparse.eye(size, format="csc")
        matrix = sparse.bmat(
            [[matrix, None], [soft, -identity], [None, -identity]], format="csc"
        )
        target_bounds = threshold - datum * np.asarray(soft.sum(axis=1)).ravel()
        right = np.r_[right, target_bounds, np.zeros(size)]
        cones.append(clarabel.NonnegativeConeT(2 * size))
        quadratic = sparse.block_diag(
            (quadratic, sparse.csc_matrix((size, size))), format="csc"
        )
        objective = np.r_[objective, costs[active]]
        count += size
    constant = 0.0
    if pins:
        # Even nanometre errors at a fixed edge can spoil a thin face's grade.
        # Substitute known heights into all constraints and the bending energy.
        nodes = list(pins)
        contacts = np.asarray(list(pins.values()), dtype=float)
        if len(nodes) == len(target):
            return contacts[np.argsort(nodes)], {
                "method": "fixed",
                "solver_status": "fixed_contacts",
                "iterations": 0,
            }
        fixed = np.zeros(count)
        fixed[nodes] = contacts - datum
        free = np.ones(count, dtype=bool)
        free[nodes] = False
        right -= matrix @ fixed
        matrix = matrix[:, free]
        linear = quadratic @ fixed
        constant = float(fixed @ (objective + 0.5 * linear))
        objective = (objective + linear)[free]
        quadratic = quadratic[free][:, free]
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.time_limit = seconds
    settings.max_iter = iterations
    settings.max_threads = 1
    settings.tol_feas = settings.tol_gap_abs = settings.tol_gap_rel = tolerance
    setup_ms = (time.perf_counter() - began) * 1000
    solver = clarabel.DefaultSolver(
        quadratic,
        objective,
        matrix,
        right,
        cones,
        settings,
    )
    solution = solver.solve()
    if str(solution.status) == "MaxTime":
        record_fit_timeout()
    heights = None
    if str(solution.status) in ("Solved", "AlmostSolved", "MaxTime", "MaxIterations"):
        values = np.asarray(solution.x)
        if pins:
            heights = np.empty(len(target))
            heights[nodes] = contacts
            heights[free[: len(target)]] = values[: len(target) - len(nodes)] + datum
        else:
            heights = values[: len(target)] + datum
    return heights, {
        "method": "cone",
        "solver_status": str(solution.status),
        "setup_ms": setup_ms,
        "solver_ms": solution.solve_time * 1000,
        "total_ms": (time.perf_counter() - began) * 1000,
        "iterations": solution.iterations,
        "reported_primal_objective": solution.obj_val + constant,
        "reported_dual_objective": solution.obj_val_dual + constant,
    }


def fit_surface_heights(
    surface: Mesh,
    grade_frames: np.ndarray,
    *,
    budget: HeightBudget = HeightBudget(),
    fixed: Mapping[int, float] | None = None,
    ranges: Mapping[int, tuple[float, float]] | None = None,
    ceiling=None,
    preferred_ceiling=None,
    area_weighted: bool = False,
    bend_length_m: float = 0.0,
) -> HeightFit:
    """Fit a height prior under norm(frame @ triangle_gradient) <= 1.

    Frames map east/north gradients to normalized longitudinal/crossfall limits.
    By default minimize maximum deviation. Area weighting uses squared error.
    A bend length penalizes curvature of the change to an area-weighted prior.
    Vertex ranges constrain contacts that may move within a given height interval.
    A ceiling constrains sparse height combinations at off-vertex contacts.
    A preferred ceiling adds a linear cost per unit above a common threshold.
    One shared vertex owns each height. Fixed contacts use the same local Z datum.
    The caller supplies a conforming nonoverlapping XY surface. Failed or expired
    solves return no mesh unless an independent whole-face/contact check passes.
    Solver imports are deferred; Clarabel is the optional transport dependency.
    Solver limits exclude measured preparation and may overrun inside one step.
    """
    began = time.perf_counter()
    if not isinstance(surface, Mesh) or not isinstance(budget, HeightBudget):
        raise ValueError("owned Mesh and explicit HeightBudget required")  # noqa: TRY004
    squared_length = float(bend_length_m) * float(bend_length_m)
    bend_weight = squared_length * squared_length
    if (
        not isfinite(bend_weight)
        or bend_length_m < 0
        or (bend_length_m and not area_weighted)
    ):
        raise ValueError("a finite nonnegative bend length requires area weighting")
    n, f = len(surface.vertices), len(surface.triangles)
    if n > budget.max_vertices or f > budget.max_faces:
        return HeightFit(
            None,
            {
                "valid": False,
                "reason": "input_budget_exhausted",
                "total_ms": (time.perf_counter() - began) * 1000,
            },
        )
    if budget.time_limit_s == 0:
        return HeightFit(
            None,
            {
                "valid": False,
                "reason": "time_budget_exhausted",
                "total_ms": (time.perf_counter() - began) * 1000,
            },
        )
    frames = np.array(grade_frames, dtype=float, copy=True)
    if (
        not f
        or frames.shape != (f, 2, 2)
        or not np.isfinite(frames).all()
        or np.any(np.linalg.det(frames) == 0)
    ):
        raise ValueError(
            "finite nonsingular 2x2 grade frame per nonempty face required"
        )
    pins = dict(fixed or {})
    if any(
        not isinstance(i, (int, np.integer)) or i < 0 or i >= n or not isfinite(h)
        for i, h in pins.items()
    ):
        raise ValueError(
            "fixed contacts must use existing vertex IDs and finite heights"
        )
    ranges = dict(ranges or {})
    if any(
        not isinstance(i, (int, np.integer))
        or not 0 <= i < n
        or not isfinite(lo)
        or not isfinite(hi)
        or lo > hi
        for i, (lo, hi) in ranges.items()
    ):
        raise ValueError(
            "height ranges require existing vertices and finite ordered limits"
        )
    if ceiling is not None:
        from scipy import sparse

        rows, bounds = ceiling
        if sparse.issparse(rows):
            rows = rows.tocsc()
        bounds = np.asarray(bounds, dtype=float)
        if (
            not sparse.issparse(rows)
            or bounds.ndim != 1
            or not len(bounds)
            or rows.shape != (len(bounds), n)
            or not np.isfinite(rows.data).all()
            or not np.isfinite(bounds).all()
        ):
            raise ValueError("finite sparse ceiling rows must match the height surface")
        ceiling = rows, bounds
    if preferred_ceiling is not None:
        threshold, costs = preferred_ceiling
        costs = np.asarray(costs, dtype=float)
        if (
            ceiling is None
            or not isfinite(threshold)
            or costs.shape != bounds.shape
            or not np.isfinite(costs).all()
            or np.any(costs <= 0)
        ):
            raise ValueError(
                "expected a finite threshold and positive cost per ceiling row"
            )
        preferred_ceiling = (threshold, costs) if np.any(bounds > threshold) else None
    xy, faces, target = (
        surface.vertices[:, :2],
        surface.triangles,
        surface.vertices[:, 2],
    )

    def range_error(heights):
        return max(
            (
                max(lo - heights[i], heights[i] - hi, 0.0)
                for i, (lo, hi) in ranges.items()
            ),
            default=0.0,
        )

    def ceiling_error(heights):
        if ceiling is None:
            return 0.0
        rows, bounds = ceiling
        return float(np.max(rows @ heights - bounds, initial=0))

    gradients = _face_gradients(xy, faces, target)
    normalized = np.einsum("fki,fi->fk", frames, gradients)
    if (
        np.linalg.norm(normalized, axis=1).max() <= 1.0 + GRADE_NORMALIZED_TOLERANCE
        and all(abs(target[i] - h) <= 1e-7 for i, h in pins.items())
        and range_error(target) <= 1e-7
        and ceiling_error(target) <= 1e-7
        and (preferred_ceiling is None or np.all(rows @ target <= threshold))
    ):
        return HeightFit(
            surface,
            {
                "valid": True,
                "reason": "",
                "solver_status": "prior_feasible",
                "maximum_height_change_m": 0.0,
                "maximum_face_grade": float(np.linalg.norm(gradients, axis=1).max()),
                "maximum_normalized_grade": float(
                    np.linalg.norm(normalized, axis=1).max()
                ),
                "maximum_pin_error_m": max(
                    (abs(target[i] - h) for i, h in pins.items()), default=0.0
                ),
                "iterations": 0,
                "total_ms": (time.perf_counter() - began) * 1000,
            },
        )

    def solve(seconds, iterations, *, balance):
        return _conic_fit(
            xy,
            faces,
            target,
            frames,
            seconds,
            iterations,
            pins,
            ranges,
            ceiling,
            area_weighted,
            bend_weight,
            preferred_ceiling,
            balance=balance,
        )

    def grades(values):
        gradients = _face_gradients(xy, faces, values)
        normalized = np.einsum("fki,fi->fk", frames, gradients)
        return gradients, float(np.linalg.norm(normalized, axis=1).max())

    heights, report = solve(budget.time_limit_s, budget.max_iterations, balance=True)
    if report["solver_status"] == "AlmostSolved" and heights is not None:
        # A scaled residual can lose a tight bridge grade after unscaling.
        seconds = budget.time_limit_s - (time.perf_counter() - began)
        iterations = budget.max_iterations - report["iterations"]
        if (
            seconds > 0
            and iterations > 0
            and grades(heights)[1] > 1 + GRADE_NORMALIZED_TOLERANCE
        ):
            heights, retry = solve(seconds, iterations, balance=False)
            for field in ("iterations", "setup_ms", "solver_ms"):
                retry[field] += report[field]
            report = retry
    reasons = {
        "MaxTime": "time_budget_without_valid_surface",
        "MaxIterations": "iteration_budget_without_valid_surface",
        "PrimalInfeasible": "infeasible_contacts_or_grade_constraints",
        "NumericalError": "solver_numerical_failure",
        "InsufficientProgress": "solver_insufficient_progress",
    }
    report.update(
        valid=False,
        reason=reasons.get(report["solver_status"], "no_valid_solver_result"),
        solver_time_limit_s=budget.time_limit_s,
        max_iterations=budget.max_iterations,
    )
    report = {
        key: value
        for key, value in report.items()
        if not isinstance(value, float) or isfinite(value)
    }
    if heights is not None and np.isfinite(heights).all():
        gradients, maximum = grades(heights)
        pin_error = max((abs(heights[i] - h) for i, h in pins.items()), default=0.0)
        report.update(
            maximum_face_grade=float(np.linalg.norm(gradients, axis=1).max()),
            maximum_normalized_grade=maximum,
            maximum_pin_error_m=pin_error,
            maximum_height_change_m=float(np.max(abs(heights - target))),
        )
        report["reason"] = "whole_face_or_contact_check_failed"
        if (
            maximum <= 1.0 + GRADE_NORMALIZED_TOLERANCE
            and pin_error <= 1e-7
            and range_error(heights) <= 1e-7
            and ceiling_error(heights) <= 1e-7
        ):
            vertices = surface.vertices.copy()
            vertices[:, 2] = heights
            report.update(
                valid=True, reason="", total_ms=(time.perf_counter() - began) * 1000
            )
            return HeightFit(Mesh(vertices, surface.triangles), report)
    report["total_ms"] = (time.perf_counter() - began) * 1000
    return HeightFit(None, report)
