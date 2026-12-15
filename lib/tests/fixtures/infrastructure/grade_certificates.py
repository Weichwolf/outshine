"""Verify contradictions in bounded grade systems during a diagnostic replay."""

from contextlib import contextmanager
from fractions import Fraction
from unittest.mock import patch

import numpy as np
from outshine.architecture.transport import (
    pavement_junction_fit,
    pavement_links,
    service_walks,
)
from scipy.optimize import linprog
from scipy.sparse import hstack


def contradiction(matrix, rhs, limit):
    """Return a positive rational exclusion margin for Ax <= b, |x| <= limit."""
    rows, columns = matrix.shape
    # Find candidate nonnegative row weights by minimizing a common slack.
    fit = linprog(
        np.r_[np.zeros(columns), 1.0],
        A_ub=hstack([matrix, -np.ones((rows, 1))]),
        b_ub=rhs,
        bounds=[(-limit, limit)] * columns + [(0.0, None)],
        method="highs-ds",
    )
    if not fit.success:
        return None

    # Treat the assembled binary coefficients as exact rationals. Even a
    # small residual in the weighted columns contributes to the lower bound.
    weights = np.maximum(0, -fit.ineqlin.marginals)
    matrix = matrix.tocsr()
    combined = [Fraction(0)] * columns
    upper = Fraction(0)
    for row in np.flatnonzero(weights):
        weight = Fraction(float(weights[row]))
        upper += weight * Fraction(float(rhs[row]))
        for i in range(matrix.indptr[row], matrix.indptr[row + 1]):
            combined[matrix.indices[i]] += weight * Fraction(float(matrix.data[i]))
    lower = -Fraction(float(limit)) * sum(map(abs, combined))
    return lower - upper if lower > upper else None


@contextmanager
def audit_ties():
    """Observe only the strict retained-walk systems during a single replay."""
    attempts = []
    retained = service_walks._retained_service_walk
    solve = pavement_junction_fit._solve
    excess_rise = pavement_links._excess_rise

    def observe(course, width, surfaces, reserved, factors, extra=(0, 0), *, ties=None):
        if factors is None:
            return retained(course, width, surfaces, reserved, factors)
        entry = {
            "walk_m": round(course.length, 3),
            "factors": factors,
            "extension": extra,
            "ties_m": ties,
            "status": "unresolved",
        }

        def measure(profile, length):
            excess = excess_rise(profile, length)
            if excess > 0:
                entry.update(status="rise bound exceeded", excess_m=float(excess))
            return excess

        def check(mesh, grid, system, rhs, scale, pinned, vertical_limit, *, budget):
            result = solve(
                mesh, grid, system, rhs, scale, pinned, vertical_limit, budget=budget
            )
            if result is None:
                matrix = system[:, :-1][:, ~pinned]
                margin = contradiction(matrix, rhs, vertical_limit)
                if margin is not None:
                    entry.update(status="infeasible mesh", margin=str(margin))
            return result

        with (
            patch.object(pavement_links, "_excess_rise", measure),
            patch.object(pavement_junction_fit, "_solve", check),
        ):
            fit = retained(course, width, surfaces, reserved, factors, extra, ties=ties)
        if fit is not None:
            entry["status"] = "candidate before site checks"
        attempts.append(entry)
        return fit

    with patch.object(service_walks, "_retained_service_walk", observe):
        yield attempts
