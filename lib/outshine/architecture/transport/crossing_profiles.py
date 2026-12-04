"""Fit intersecting route profiles with exact clearance on their overlap."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import surface_overlay, triangle_weights

from .heights import HeightBudget

DEFAULT_BUDGET = HeightBudget(time_limit_s=2.0)
CLEARANCE_TOLERANCE_M = 1e-7


@dataclass(frozen=True, slots=True)
class ProfileCrossing:
    above: int
    below: int
    area: shapely.Geometry
    clearance_m: float


@dataclass(frozen=True, slots=True)
class ProfileJoin:
    first: int
    second: int
    contact: shapely.Point | shapely.LineString


def _overlap_rows(first, second, area, surfaces, offsets, *, boundary=False):
    above, below = surfaces[first], surfaces[second]
    xy, a, b = surface_overlay(above, below, area, boundary=boundary)
    if not len(xy):
        return None
    upper, lower = above.triangles[a], below.triangles[b]
    weights = np.c_[
        -triangle_weights(above.vertices[upper, :2], xy),
        triangle_weights(below.vertices[lower, :2], xy),
    ]
    variables = np.c_[upper // 2 + offsets[first], lower // 2 + offsets[second]]
    return sparse.coo_matrix(
        (weights.ravel(), (np.repeat(np.arange(len(xy)), 6), variables.ravel())),
        shape=(len(xy), offsets[-1]),
    ).tocsr()


def fit_crossing_profiles(
    profiles, crossings, *, joins=(), cost_weights=None, budget=DEFAULT_BUDGET
):
    profiles, crossings, joins = tuple(profiles), tuple(crossings), tuple(joins)
    if not profiles or any(profile is None for profile in profiles):
        return ()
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
        return ()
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
        if (
            not 0 <= crossing.above < len(profiles)
            or not 0 <= crossing.below < len(profiles)
            or crossing.above == crossing.below
            or not np.isfinite(crossing.clearance_m)
            or crossing.clearance_m <= 0
        ):
            raise ValueError(
                "A crossing needs distinct valid profiles and positive clearance"
            )
        contact = _overlap_rows(
            crossing.above, crossing.below, crossing.area, surfaces, offsets
        )
        if contact is None:
            return ()
        rows += contact.shape[0]
        if rows > budget.max_faces:
            return ()
        overlap.append(contact)
        clearance.append(np.full(contact.shape[0], -crossing.clearance_m))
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
            return ()
        rows += contact.shape[0]
        if rows > budget.max_faces:
            return ()
        joined.append(contact)
    equality = sparse.vstack(joined, format="csr") if joined else None
    local = (
        profiles[0].matrix
        if len(profiles) == 1
        else sparse.block_diag([profile.matrix for profile in profiles], format="csr")
    )
    matrix = sparse.vstack([local, *overlap], format="csr") if overlap else local
    limits = np.concatenate([*(profile.limits for profile in profiles), *clearance])
    bounds = [bound for profile in profiles for bound in profile.bounds]
    fit = linprog(
        np.concatenate(
            [
                profile.cost * w
                for profile, w in zip(profiles, cost_weights, strict=True)
            ]
        ),
        A_ub=matrix,
        b_ub=limits,
        A_eq=equality,
        b_eq=np.zeros(equality.shape[0]) if equality is not None else None,
        bounds=bounds,
        method="highs",
        options={
            "time_limit": budget.time_limit_s,
            "primal_feasibility_tolerance": 1e-8,
        },
    )
    if (
        not fit.success
        or not np.isfinite(fit.x).all()
        or (matrix @ fit.x - limits).max(initial=0) > CLEARANCE_TOLERANCE_M
        or (
            equality is not None and abs(equality @ fit.x).max() > CLEARANCE_TOLERANCE_M
        )
    ):
        return ()
    return tuple(
        profile.mesh(fit.x[start:stop])
        for profile, start, stop in zip(
            profiles, offsets[:-1], offsets[1:], strict=True
        )
    )
