"""Bounded longitudinal profiles for level rail cross-sections."""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from outshine.contracts import Mesh

from .passage_pavement import PavementProfile, profile_triangles, triangle_weights
from .rail_approaches import MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_ballast import overpass_ballast_limits, tunnel_roof_contacts


@dataclass(frozen=True, slots=True)
class BallastProfile:
    station: np.ndarray
    points: np.ndarray
    faces: np.ndarray
    matrix: sparse.csr_matrix
    limits: np.ndarray
    bounds: list

    @property
    def cost(self):
        return np.r_[np.zeros(len(self.station)), np.ones(len(self.station))]

    def end_rows(self, end):
        """Height and grade measured into the profile from either end."""
        count = len(self.station)
        terminal, neighbor = (0, 1) if end == 0 else (count - 1, count - 2)
        run = abs(self.station[neighbor] - self.station[terminal])
        return sparse.csr_matrix(
            ([1, -1 / run, 1 / run], ([0, 1, 1], [terminal, terminal, neighbor])),
            shape=(2, 2 * count),
        )

    def mesh(self, fit):
        heights = np.repeat(fit[: len(self.station)], 2)
        return Mesh(np.c_[self.points, heights], self.faces[:, ::-1])


def profile_floor(cells, tunnels):
    floor = np.full(len(cells), -np.inf)
    cells_index = shapely.STRtree(cells)
    for tunnel in tunnels:
        cell, _, bounds = tunnel_roof_contacts(tunnel, cells_index)
        np.maximum.at(floor, cell, bounds)
    return np.maximum(np.r_[-np.inf, floor], np.r_[floor, -np.inf])


def ballast_profile(
    station,
    sections,
    prior,
    floor,
    overpasses=(),
    *,
    ends=None,
    fixed_stations=(),
    maximum_grade=MAXIMUM_RAIL_GRADE,
    maximum_grade_change=MAXIMUM_GRADE_CHANGE,
):
    count = len(station)
    index = np.arange(count)
    edges = np.c_[index[:-1], index[1:]]
    steps = np.diff(station)
    target = np.c_[index, index + count]
    xyz = sections.reshape(-1, 2)
    faces = profile_triangles(count, width=2)
    pavement = PavementProfile(
        xyz, faces, np.repeat(index, 2), np.zeros(len(xyz)), prior
    )
    guides = SimpleNamespace(sections=sections)
    panels, gains, _ = pavement.longitudinal_grade_terms(guides)
    grade = gains[:, None] * [-1, 1]
    curvature = np.c_[1 / steps[:-1], -1 / steps[:-1] - 1 / steps[1:], 1 / steps[1:]]
    batches = [
        (target, np.tile([1, -1], (count, 1)), prior),
        (target, np.tile([-1, -1], (count, 1)), -prior),
        (edges[panels], grade, np.full(len(panels), maximum_grade)),
        (edges[panels], -grade, np.full(len(panels), maximum_grade)),
        (
            np.c_[index[:-2], index[1:-1], index[2:]],
            curvature,
            maximum_grade_change * (steps[:-1] + steps[1:]) / 2,
        ),
        (
            np.c_[index[:-2], index[1:-1], index[2:]],
            -curvature,
            maximum_grade_change * (steps[:-1] + steps[1:]) / 2,
        ),
    ]
    limits = [(float(z) if np.isfinite(z) else None, None) for z in floor]
    if overpasses:
        triangles = xyz[faces]
        surface = shapely.STRtree(shapely.polygons(triangles))
        for face, xy, ceiling in overpass_ballast_limits(overpasses, surface):
            batches.append(
                (faces[face] // 2, triangle_weights(triangles[face], xy), ceiling)
            )
        ends = prior[[0, -1]] if ends is None else ends
        if np.any(floor[[0, -1]] > ends):
            return None
        limits[0] = (ends[0], ends[0])
        limits[-1] = (ends[1], ends[1])
    for i, z in fixed_stations:
        lower, upper = limits[i]
        if (
            not np.isfinite(z)
            or (lower is not None and z < lower)
            or (upper is not None and z > upper)
        ):
            return None
        limits[i] = (z, z)
    limits.extend([(0, None)] * count)
    rows, columns, data, rhs = [], [], [], []
    offset = 0
    for indices, weights, bounds in batches:
        rows.append(np.repeat(offset + np.arange(len(indices)), indices.shape[1]))
        columns.append(indices.ravel())
        data.append(weights.ravel())
        rhs.append(bounds)
        offset += len(bounds)
    matrix = sparse.coo_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(columns))),
        shape=(offset, 2 * count),
    ).tocsr()
    return BallastProfile(station, xyz, faces, matrix, np.concatenate(rhs), limits)


def fit_ballast(
    station, sections, prior, floor, overpasses=(), *, ends=None, fixed_stations=()
):
    profile = ballast_profile(
        station,
        sections,
        prior,
        floor,
        overpasses,
        ends=ends,
        fixed_stations=fixed_stations,
    )
    if profile is None:
        return None
    fit = linprog(
        profile.cost,
        A_ub=profile.matrix,
        b_ub=profile.limits,
        bounds=profile.bounds,
        method="highs",
        options={"time_limit": 2.0},
    )
    return profile.mesh(fit.x) if fit.success else None
