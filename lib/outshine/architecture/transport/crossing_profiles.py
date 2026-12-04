"""Fit intersecting route profiles with exact clearance on their overlap."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    face_height,
    surface_overlay,
    triangle_weights,
)

from .heights import HeightBudget

DEFAULT_BUDGET = HeightBudget(time_limit_s=2.0)
CLEARANCE_TOLERANCE_M = 1e-7


@dataclass(frozen=True, slots=True)
class ProfileCrossing:
    above: int
    below: int | Mesh
    area: shapely.Geometry
    clearance_m: float


@dataclass(frozen=True, slots=True)
class ProfileJoin:
    first: int
    second: int
    contact: shapely.Point | shapely.LineString


@dataclass(frozen=True, slots=True)
class CrossingProfileProblem:
    profiles: tuple
    offsets: np.ndarray
    matrix: sparse.csr_matrix
    limits: np.ndarray
    equality: sparse.csr_matrix | None
    bounds: tuple
    cost: np.ndarray

    def accepts(self, heights):
        return (
            heights.shape == self.cost.shape
            and np.isfinite(heights).all()
            and (self.matrix @ heights - self.limits).max(initial=0)
            <= CLEARANCE_TOLERANCE_M
            and (
                self.equality is None
                or abs(self.equality @ heights).max(initial=0) <= CLEARANCE_TOLERANCE_M
            )
            and all(
                (lo is None or value >= lo - CLEARANCE_TOLERANCE_M)
                and (hi is None or value <= hi + CLEARANCE_TOLERANCE_M)
                for value, (lo, hi) in zip(heights, self.bounds, strict=True)
            )
        )

    def meshes(self, heights):
        return tuple(
            profile.mesh(heights[start:stop])
            for profile, start, stop in zip(
                self.profiles, self.offsets[:-1], self.offsets[1:], strict=True
            )
        )


def crossing_surface(surfaces, reference):
    return reference if isinstance(reference, Mesh) else surfaces[reference]


def height_difference_rows(surfaces, references, xy, faces, offsets, strides, size):
    weights, variables = [], []
    fixed = np.zeros(len(xy))
    for sign, reference, selected in zip((1, -1), references, faces, strict=True):
        surface = crossing_surface(surfaces, reference)
        if isinstance(reference, Mesh):
            fixed += sign * face_height(surface, selected, xy)
            continue
        corners = surface.triangles[selected]
        weights.append(sign * triangle_weights(surface.vertices[corners, :2], xy))
        variables.append(offsets[reference] + corners // strides[reference])
    rows = sparse.coo_matrix(
        (
            np.column_stack(weights).ravel(),
            (
                np.repeat(np.arange(len(xy)), 3 * len(weights)),
                np.column_stack(variables).ravel(),
            ),
        ),
        shape=(len(xy), size),
    )
    return rows, fixed


def _overlap_rows(first, second, area, surfaces, offsets, *, boundary=False):
    above, below = surfaces[first], crossing_surface(surfaces, second)
    xy, a, b = surface_overlay(above, below, area, boundary=boundary)
    if not len(xy):
        return None
    return height_difference_rows(
        surfaces,
        (second, first),
        xy,
        (b, a),
        offsets,
        (2,) * len(surfaces),
        offsets[-1],
    )


def crossing_profile_problem(
    profiles, crossings, *, joins=(), cost_weights=None, budget=DEFAULT_BUDGET
):
    profiles, crossings, joins = tuple(profiles), tuple(crossings), tuple(joins)
    if not profiles or any(profile is None for profile in profiles):
        return None
    cost_weights = (
        np.ones(len(profiles)) if cost_weights is None else np.asarray(cost_weights)
    )
    if (
        cost_weights.shape != (len(profiles),)
        or not np.isfinite(cost_weights).all()
        or (cost_weights <= 0).any()
    ):
        raise ValueError("Each profile needs a positive finite fit weight")
    offsets = np.r_[0, np.cumsum([profile.matrix.shape[1] for profile in profiles])]
    rows = sum(profile.matrix.shape[0] for profile in profiles)
    if (crossings or joins) and (
        offsets[-1] > budget.max_vertices or rows > budget.max_faces
    ):
        return None
    surfaces = (
        tuple(
            Mesh(np.c_[profile.points, np.zeros(len(profile.points))], profile.faces)
            for profile in profiles
        )
        if crossings or joins
        else ()
    )
    overlap, clearance = [], []
    for crossing in crossings:
        fixed_floor = isinstance(crossing.below, Mesh)
        if (
            not 0 <= crossing.above < len(profiles)
            or (
                not fixed_floor
                and (
                    not 0 <= crossing.below < len(profiles)
                    or crossing.above == crossing.below
                )
            )
            or not np.isfinite(crossing.clearance_m)
            or crossing.clearance_m <= 0
        ):
            raise ValueError(
                "A crossing needs distinct profiles or a fixed lower surface and positive clearance"
            )
        if fixed_floor and len(crossing.below.triangles) > budget.max_faces:
            return None
        contact = _overlap_rows(
            crossing.above, crossing.below, crossing.area, surfaces, offsets
        )
        if contact is None:
            return None
        matrix, fixed = contact
        rows += matrix.shape[0]
        if rows > budget.max_faces:
            return None
        overlap.append(matrix)
        clearance.append(-crossing.clearance_m - fixed)
    joined = []
    for join in joins:
        if (
            not 0 <= join.first < len(profiles)
            or not 0 <= join.second < len(profiles)
            or join.first == join.second
            or not isinstance(join.contact, (shapely.Point, shapely.LineString))
            or join.contact.is_empty
        ):
            raise ValueError(
                "A join needs distinct valid profiles and a contact point or line"
            )
        contact = _overlap_rows(
            join.first, join.second, join.contact, surfaces, offsets, boundary=True
        )
        if contact is None:
            return None
        matrix, _ = contact
        rows += matrix.shape[0]
        if rows > budget.max_faces:
            return None
        joined.append(matrix)
    equality = sparse.vstack(joined, format="csr") if joined else None
    local = (
        profiles[0].matrix
        if len(profiles) == 1
        else sparse.block_diag([profile.matrix for profile in profiles], format="csr")
    )
    matrix = sparse.vstack([local, *overlap], format="csr") if overlap else local
    limits = np.concatenate([*(profile.limits for profile in profiles), *clearance])
    return CrossingProfileProblem(
        profiles,
        offsets,
        matrix,
        limits,
        equality,
        tuple(bound for profile in profiles for bound in profile.bounds),
        np.concatenate(
            [
                profile.cost * w
                for profile, w in zip(profiles, cost_weights, strict=True)
            ]
        ),
    )


def linear_profile_fit(problem, budget):
    fit = linprog(
        problem.cost,
        A_ub=problem.matrix,
        b_ub=problem.limits,
        A_eq=problem.equality,
        b_eq=np.zeros(problem.equality.shape[0])
        if problem.equality is not None
        else None,
        bounds=problem.bounds,
        method="highs",
        options={
            "time_limit": budget.time_limit_s,
            "primal_feasibility_tolerance": 1e-8,
        },
    )
    return problem.meshes(fit.x) if fit.success and problem.accepts(fit.x) else ()


def fit_crossing_profiles(
    profiles, crossings, *, joins=(), cost_weights=None, budget=DEFAULT_BUDGET
):
    problem = crossing_profile_problem(
        profiles, crossings, joins=joins, cost_weights=cost_weights, budget=budget
    )
    return linear_profile_fit(problem, budget) if problem is not None else ()
