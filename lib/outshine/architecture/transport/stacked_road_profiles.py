"""Fit smooth, vertically separated road surfaces with fixed ground and deck ties."""

from collections import defaultdict
from dataclasses import dataclass, replace
from time import monotonic

import clarabel
import numpy as np
import shapely
from scipy.sparse import block_diag, coo_matrix, csc_matrix, vstack
from scipy.sparse.csgraph import connected_components

from outshine.architecture.transport.road_bridge_networks import (
    APPROACH_SLOPE_SAMPLE_M,
    CONTACT_TOLERANCE_M,
    _bridge_surface_problem,
    _contact_matrix,
    _longitudinal_profile,
)
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import surface_overlay

from .heights import solve_profile_heights

STACKED_ROAD_TIME_LIMIT_S = 12.0


@dataclass(frozen=True, slots=True)
class RoadSurface:
    pavement: Mesh
    axes: tuple[shapely.LineString, ...]
    anchors: tuple[shapely.LineString, ...]
    grade_limits: np.ndarray
    ground_relief_m: float


@dataclass(frozen=True, slots=True)
class RoadOpening:
    upper: int
    lower: int
    footprint: shapely.Polygon
    pavement_separation_m: float


def _road_problem(road, ground, source):
    if not np.isfinite(road.ground_relief_m) or road.ground_relief_m < 0:
        raise ValueError("nonnegative finite ground relief required")
    problem = _bridge_surface_problem(
        road.pavement,
        road.axes,
        road.grade_limits,
        road.anchors,
        (),
        (),
        ground,
        source,
        terrain_relief_m=road.ground_relief_m,
    )
    if problem is None:
        return None
    profiled = _longitudinal_profile(problem, road.axes)
    if profiled is problem and any(
        axis.length > 2 * APPROACH_SLOPE_SAMPLE_M for axis in road.axes
    ):
        return None
    return profiled


def _opening_constraints(roads, openings, road_columns):
    if not openings:
        return csc_matrix((0, road_columns[-1])), np.empty(0), np.zeros(1, dtype=int)
    surfaces = [road.pavement for road in roads]
    outlines = [
        shapely.union_all(shapely.polygons(mesh.vertices[mesh.triangles, :2]))
        for mesh in surfaces
    ]
    rows, columns, values, limits = [], [], [], []
    count = 0
    for opening in openings:
        high, low = opening.upper, opening.lower
        area, distance = opening.footprint, opening.pavement_separation_m
        tolerance = area.length * CONTACT_TOLERANCE_M
        if any(
            area.difference(outlines[index]).area > tolerance for index in (high, low)
        ):
            return None
        points, above, below = surface_overlay(surfaces[high], surfaces[low], area)
        if not len(points):
            return None
        for index, faces, sign in ((high, above, -1), (low, below, 1)):
            mesh = surfaces[index]
            contact = _contact_matrix(
                mesh.vertices[:, :2], mesh.triangles, faces, points
            ).tocoo()
            rows.append(contact.row + count)
            columns.append(contact.col + road_columns[index])
            values.append(sign * contact.data)
        limits.append(np.full(len(points), -distance, dtype=float))
        count += len(points)
    matrix = coo_matrix(
        (np.concatenate(values), (np.concatenate(rows), np.concatenate(columns))),
        shape=(count, road_columns[-1]),
    )
    return (
        matrix.tocsc(),
        np.concatenate(limits),
        np.r_[0, np.cumsum(list(map(len, limits)))],
    )


def _opening_graph(roads, openings):
    indices = tuple(zip(*((o.upper, o.lower) for o in openings), strict=True))
    graph = coo_matrix(
        (np.ones(len(openings)), indices), shape=(len(roads), len(roads))
    )
    return (graph + graph.T).tocsr()


def _local_openings(openings, members):
    local = {index: i for i, index in enumerate(members)}
    return tuple(
        replace(o, upper=local[o.upper], lower=local[o.lower]) for o in openings
    )


def fit_stacked_road_profiles(roads, openings, ground, source):
    if not openings:
        raise ValueError("at least one required opening")
    for opening in openings:
        high, low = opening.upper, opening.lower
        separation = opening.pavement_separation_m
        if (
            high == low
            or not 0 <= min(high, low) <= max(high, low) < len(roads)
            or not np.isfinite(separation)
            or separation <= 0
        ):
            raise ValueError("opening requires two distinct roads and a positive gap")

    graph = _opening_graph(roads, openings)
    count, owners = connected_components(graph, directed=False)
    if count == 1:
        return _fit_opening_component(roads, openings, ground, source, graph)
    parts, contacts = defaultdict(list), defaultdict(list)
    for index, owner in enumerate(owners):
        parts[owner].append(index)
    for opening in openings:
        contacts[owners[opening.upper]].append(opening)
    result = [None] * len(roads)
    for owner, members in parts.items():
        fitted = _fit_opening_component(
            tuple(roads[index] for index in members),
            _local_openings(contacts[owner], members),
            ground,
            source,
            graph[members][:, members],
        )
        if fitted is None:
            return None
        for index, mesh in zip(members, fitted, strict=True):
            result[index] = mesh
    return tuple(result)


def _fit_opening_component(roads, openings, ground, source, graph):
    deadline = monotonic() + STACKED_ROAD_TIME_LIMIT_S
    problems = [_road_problem(road, ground, source) for road in roads]
    if any(problem is None for problem in problems):
        return None
    columns = np.r_[0, np.cumsum([len(road.pavement.vertices) for road in roads])]
    clearances = _opening_constraints(roads, openings, columns)
    if clearances is None:
        return None
    constraints, limits, _opening_rows = clearances
    optimize = getattr(source, "optimize_bridge_surfaces", True)
    if len(roads) > 2 and not optimize:
        separated = _fit_fixed_road_branches(
            problems, openings, graph, clearances, columns, deadline
        )
        if separated is not None:
            return separated
    return _fit_opening_group(
        problems, constraints, limits, deadline, optimize=optimize
    )


def _fit_fixed_road_branches(problems, openings, graph, clearances, columns, deadline):
    fixed = int(np.argmax(graph.getnnz(axis=1)))
    free = np.delete(np.arange(len(problems)), fixed)
    count, branches = connected_components(graph[free][:, free], directed=False)
    if count <= 1:
        return None
    problem = problems[fixed]
    deck = problem.surface
    if not problem.validate(deck.vertices[:, 2], 0.0):
        return None

    matrix, maximum, rows = clearances
    fixed_columns = slice(columns[fixed], columns[fixed + 1])
    limits = maximum - matrix[:, fixed_columns] @ deck.vertices[:, 2]
    parts, contacts = defaultdict(list), defaultdict(list)
    branch = dict(zip(free, branches, strict=True))
    for index in free:
        parts[branch[index]].append(index)
    for index, opening in enumerate(openings):
        neighbor = opening.lower if opening.upper == fixed else opening.upper
        contacts[branch[neighbor]].append(np.arange(rows[index], rows[index + 1]))
    result = [None] * len(problems)
    result[fixed] = deck
    for owner, indices in parts.items():
        local_rows = np.concatenate(contacts[owner])
        local_columns = np.concatenate(
            [np.arange(columns[index], columns[index + 1]) for index in indices]
        )
        fitted = _fit_opening_group(
            [problems[index] for index in indices],
            matrix[:, local_columns][local_rows],
            limits[local_rows],
            deadline,
            optimize=False,
        )
        if fitted is None:
            return None
        for index, mesh in zip(indices, fitted, strict=True):
            result[index] = mesh
    return tuple(result)


def _fit_opening_group(problems, openings, maximum, deadline, *, optimize):
    systems, bounds, cones = zip(*(p.constraints(0.0) for p in problems), strict=True)
    matrix = vstack((block_diag(systems), openings), format="csc")
    row_scale = 1 / np.maximum(abs(matrix).max(axis=1).toarray().ravel(), 1)
    offsets = np.cumsum([len(p.linear) for p in problems[:-1]])

    def valid(heights):
        return np.max(openings @ heights - maximum, initial=0.0) <= 2e-6 and all(
            p.validate(z, 0.0)
            for p, z in zip(problems, np.split(heights, offsets), strict=True)
        )

    objective = None
    if optimize:
        cost = block_diag([p.objective for p in problems], format="csc")
        linear = np.concatenate([p.linear for p in problems])
        scale = 1 / max(1, np.percentile(cost.diagonal(), 95))
        objective = (cost * scale, linear * scale)
    heights = solve_profile_heights(
        matrix.multiply(row_scale[:, None]).tocsc(),
        np.r_[np.concatenate(bounds), maximum] * row_scale,
        [cone for group in cones for cone in group]
        + ([clarabel.NonnegativeConeT(len(maximum))] if len(maximum) else []),
        np.concatenate([p.surface.vertices[:, 2] for p in problems]),
        valid,
        deadline,
        objective,
    )
    if heights is None:
        return None
    return tuple(
        Mesh(np.c_[p.surface.vertices[:, :2], z], p.surface.triangles)
        for p, z in zip(problems, np.split(heights, offsets), strict=True)
    )
