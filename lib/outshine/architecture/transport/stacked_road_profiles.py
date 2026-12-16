"""Fit smooth, vertically separated road surfaces with fixed ground and deck ties."""

from collections import defaultdict
from dataclasses import dataclass, replace
from time import monotonic

import clarabel
import numpy as np
import shapely
from scipy.sparse import block_diag, coo_matrix, csc_matrix, diags, eye, triu, vstack
from scipy.sparse.csgraph import connected_components

from outshine.architecture.transport.road_bridges import APPROACH_SLOPE_SAMPLE_M
from outshine.architecture.transport.road_surface_constraints import (
    BridgeSurfaceProblem,
    bridge_surface_problem,
    contact_matrix,
    longitudinal_profile,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, surface_overlay

from .crossing_profiles import height_difference_rows
from .heights import solve_profile_heights
from .road_grade_contacts import (
    pavement_contact_profiles,
    pavement_seam_step,
    surface_index,
)

STACKED_ROAD_TIME_LIMIT_S = 12.0
COMPACT_PROFILE_VARIABLE_LIMIT = 2048
COMPACT_PROFILE_ROW_LIMIT = 131072
COMPACT_PROFILE_NONZERO_LIMIT = 1048576
COMPACT_PROFILE_SPACING_M = (4 * APPROACH_SLOPE_SAMPLE_M,)
COMPACT_CROSSFALL_SPACING_M = (2 * APPROACH_SLOPE_SAMPLE_M, APPROACH_SLOPE_SAMPLE_M)
COMPACT_PROFILE_TIME_LIMIT_S = 1.0


@dataclass(frozen=True, slots=True)
class RoadSurface:
    """Pavement with optional height offsets from a sparse basis; no columns fix it."""

    pavement: Mesh
    axes: tuple[shapely.LineString, ...]
    anchors: tuple[shapely.LineString, ...]
    grade_limits: np.ndarray
    ground_relief_m: float
    terrain_relief_area: shapely.Geometry | None = None
    clearance_floors: tuple = ()
    clearance_ceilings: tuple = ()
    lower_routes: tuple = ()
    water_crossings: tuple = ()
    height_basis: csc_matrix | None = None
    adjustment_weight: float | None = None


@dataclass(frozen=True, slots=True)
class RoadOpening:
    upper: int
    lower: int
    footprint: shapely.Polygon
    pavement_separation_m: float


def crossing_area(upper, lower, *, seam=None):
    overlap = upper.intersection(lower)
    if seam is not None:
        overlap = overlap.difference(seam.buffer(CONTACT_TOLERANCE_M))
    return polygonal_area(overlap)


def _road_problem(road, ground, source):
    basis = road.height_basis
    count = len(road.pavement.vertices)
    if basis is not None:
        if basis.shape[0] != count or not np.isfinite(basis.data).all():
            raise ValueError(
                "A road needs a finite height basis for its pavement vertices"
            )
        if basis.shape[1] == 0:
            return BridgeSurfaceProblem(
                road.pavement,
                csc_matrix((count, count)),
                np.zeros(count),
                csc_matrix((0, count)),
                np.empty(0),
                np.empty(0, dtype=int),
                np.empty(0, dtype=bool),
            )
    if not np.isfinite(road.ground_relief_m) or road.ground_relief_m < 0:
        raise ValueError("nonnegative finite ground relief required")
    problem = bridge_surface_problem(
        road.pavement,
        road.axes,
        road.grade_limits,
        road.anchors,
        road.lower_routes,
        road.water_crossings,
        ground,
        source,
        clearance_floors=road.clearance_floors,
        clearance_ceilings=road.clearance_ceilings,
        terrain_relief_m=road.ground_relief_m,
        terrain_relief_area=road.terrain_relief_area,
        allow_unanchored=not road.anchors,
    )
    if problem is None:
        return None
    profiled = longitudinal_profile(problem, road.axes)
    if profiled is problem and any(
        axis.length > 2 * APPROACH_SLOPE_SAMPLE_M for axis in road.axes
    ):
        return None
    return profiled


def _opening_constraints(surfaces, openings, columns_by_surface):
    if not openings:
        return (
            csc_matrix((0, columns_by_surface[-1])),
            np.empty(0),
            np.zeros(1, dtype=int),
        )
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
            contact = contact_matrix(
                mesh.vertices[:, :2], mesh.triangles, faces, points
            ).tocoo()
            rows.append(contact.row + count)
            columns.append(contact.col + columns_by_surface[index])
            values.append(sign * contact.data)
        limits.append(np.full(len(points), -distance, dtype=float))
        count += len(points)
    matrix = coo_matrix(
        (np.concatenate(values), (np.concatenate(rows), np.concatenate(columns))),
        shape=(count, columns_by_surface[-1]),
    )
    return (
        matrix.tocsc(),
        np.concatenate(limits),
        np.r_[0, np.cumsum(list(map(len, limits)))],
    )


def fit_profile_opening(upper, lower, area, separation, deadline):
    surfaces = upper.surface, lower.surface
    columns = np.r_[0, np.cumsum([len(surface.vertices) for surface in surfaces])]
    opening = RoadOpening(0, 1, area, separation)
    constraints = _opening_constraints(surfaces, (opening,), columns)
    if constraints is None:
        return None
    rows, limits, _ = constraints
    return _fit_opening_group(
        (upper, lower), rows, limits, deadline, optimize=True, prefer_objective=True
    )


def _seam_constraints(roads, joins, columns):
    surfaces = tuple(road.pavement for road in roads)
    strides = (1,) * len(surfaces)
    rows = []
    for join in joins:
        a, b = join.first, join.second
        xy, first, second = surface_overlay(
            surfaces[a], surfaces[b], join.contact, boundary=True
        )
        if not len(xy):
            contact = _seam_profile(surfaces[a], surfaces[b], join.contact)
            if contact is None:
                return None
            xy, first, second = contact
        matrix, _ = height_difference_rows(
            surfaces, (a, b), xy, (first, second), columns, strides, columns[-1]
        )
        rows.append(matrix)
    return vstack(rows, format="csc") if rows else csc_matrix((0, columns[-1]))


def _seam_profile(first, second, edge):
    surfaces = (first, second)
    indices = tuple(surface_index(mesh) for mesh in surfaces)
    profiles = [
        pavement_contact_profiles(mesh, index, edge)
        for mesh, index in zip(surfaces, indices, strict=True)
    ]
    if not all(profiles):
        return None
    xy = np.unique(
        shapely.get_coordinates([part for profile in profiles for part in profile]),
        axis=0,
    )
    samples = shapely.points(xy)
    return xy, *(index.nearest(samples) for index in indices)


def _contact_graph(roads, openings, joins):
    pairs = [(o.upper, o.lower) for o in openings] + [
        (join.first, join.second) for join in joins
    ]
    indices = tuple(np.asarray(pairs, dtype=int).reshape(-1, 2).T)
    graph = coo_matrix((np.ones(len(pairs)), indices), shape=(len(roads), len(roads)))
    return (graph + graph.T).tocsr()


def fit_stacked_road_profiles(
    roads, openings, ground, source, *, joins=(), deadline=None
):
    openings, joins = tuple(openings), tuple(joins)
    if not openings and not joins:
        raise ValueError("at least one road opening or seam required")
    for join in joins:
        a, b = join.first, join.second
        if (
            a == b
            or not 0 <= min(a, b) <= max(a, b) < len(roads)
            or not isinstance(join.contact, shapely.LineString)
            or join.contact.length <= CONTACT_TOLERANCE_M
        ):
            raise ValueError(
                "a road seam requires two distinct roads and a shared edge"
            )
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

    openings = tuple(
        sorted(
            openings,
            key=lambda entry: (
                entry.upper,
                entry.lower,
                entry.pavement_separation_m,
                entry.footprint.wkb,
            ),
        )
    )
    joins = tuple(
        sorted(joins, key=lambda entry: (entry.first, entry.second, entry.contact.wkb))
    )
    graph = _contact_graph(roads, openings, joins)
    count, owners = connected_components(graph, directed=False)
    if count == 1:
        return _fit_opening_component(
            roads, openings, joins, ground, source, graph, deadline
        )
    parts, contacts, seams = defaultdict(list), defaultdict(list), defaultdict(list)
    for index, owner in enumerate(owners):
        parts[owner].append(index)
    for opening in openings:
        contacts[owners[opening.upper]].append(opening)
    for join in joins:
        seams[owners[join.first]].append(join)
    result = [None] * len(roads)
    for owner, members in parts.items():
        local = {index: i for i, index in enumerate(members)}
        fitted = _fit_opening_component(
            tuple(roads[index] for index in members),
            tuple(
                replace(o, upper=local[o.upper], lower=local[o.lower])
                for o in contacts[owner]
            ),
            tuple(
                replace(join, first=local[join.first], second=local[join.second])
                for join in seams[owner]
            ),
            ground,
            source,
            graph[members][:, members],
            deadline,
        )
        if fitted is None:
            return None
        for index, mesh in zip(members, fitted, strict=True):
            result[index] = mesh
    return tuple(result)


def _fit_opening_component(roads, openings, joins, ground, source, graph, deadline):
    now = monotonic()
    local_deadline = now + STACKED_ROAD_TIME_LIMIT_S
    deadline = local_deadline if deadline is None else min(deadline, local_deadline)
    if now >= deadline:
        return None
    bases = tuple(road.height_basis for road in roads)
    anchored = np.array(
        [
            bool(road.anchors) or (basis is not None and basis.shape[1] == 0)
            for road, basis in zip(roads, bases, strict=True)
        ]
    )
    if not anchored.all():
        _, owners = connected_components(
            _contact_graph(roads, (), joins), directed=False
        )
        if not np.isin(owners, owners[anchored]).all():
            return None
    problems = [_road_problem(road, ground, source) for road in roads]
    if any(problem is None for problem in problems):
        return None
    columns = np.r_[0, np.cumsum([len(road.pavement.vertices) for road in roads])]
    clearances = _opening_constraints(
        tuple(road.pavement for road in roads), openings, columns
    )
    if clearances is None:
        return None
    constraints, limits, _opening_rows = clearances
    seams = _seam_constraints(roads, joins, columns)
    if seams is None:
        return None
    optimize = getattr(source, "optimize_bridge_surfaces", True)
    weights = tuple(road.adjustment_weight for road in roads)
    minimum_adjustment = any(weight is not None for weight in weights)
    constrained_shape = minimum_adjustment or any(basis is not None for basis in bases)
    if len(roads) > 2 and not optimize and not joins and not constrained_shape:
        separated = _fit_movable_road_groups(
            problems, openings, graph, clearances, columns, deadline
        )
        if separated is not None:
            return separated
    fitted = _fit_opening_group(
        problems,
        constraints,
        limits,
        deadline,
        optimize=optimize,
        seams=seams,
        bases=bases if constrained_shape else (),
        adjustment_weights=weights if minimum_adjustment else (),
    )
    if fitted is None:
        return None
    indices = {}
    for join in joins:
        for i in (join.first, join.second):
            if i not in indices:
                indices[i] = surface_index(fitted[i])
        gap = pavement_seam_step(
            fitted[join.first],
            fitted[join.second],
            join.contact,
            indices=(indices[join.first], indices[join.second]),
        )
        if gap is None or gap > CONTACT_TOLERANCE_M:
            return None
    return fitted


def _fit_movable_road_groups(problems, openings, graph, clearances, columns, deadline):
    matrix, maximum, rows = clearances
    matrix = matrix.tocsr()
    surfaces = [problem.surface for problem in problems]
    heights = [surface.vertices[:, 2] for surface in surfaces]
    individually_valid = np.array(
        [problem.validate(z, 0.0) for problem, z in zip(problems, heights, strict=True)]
    )
    movable = ~individually_valid
    initial = np.concatenate(heights)
    failed = np.maximum.reduceat(matrix @ initial - maximum, rows[:-1]) > 2e-6
    for violates_clearance, opening in zip(failed, openings, strict=True):
        if (
            violates_clearance
            and individually_valid[opening.upper]
            and individually_valid[opening.lower]
        ):
            movable[opening.lower] = True
    if not movable.any():
        return tuple(surfaces)
    if movable.all():
        return None

    free = np.flatnonzero(movable)
    _, branches = connected_components(graph[free][:, free], directed=False)
    fixed_heights = initial.copy()
    for index in free:
        fixed_heights[columns[index] : columns[index + 1]] = 0
    limits = maximum - matrix @ fixed_heights
    parts, contacts = defaultdict(list), defaultdict(list)
    local_columns = np.full(len(initial), -1, dtype=int)
    branch = np.full(len(problems), -1, dtype=int)
    branch[free] = branches
    for index, owner in zip(free, branches, strict=True):
        parts[owner].append(index)
    for index, opening in enumerate(openings):
        # Both movable ends of an opening share the same component.
        owner = max(branch[opening.upper], branch[opening.lower])
        if owner >= 0:
            contacts[owner].append(np.arange(rows[index], rows[index + 1]))
    result = surfaces.copy()
    for owner, indices in parts.items():
        local_rows = np.concatenate(contacts[owner])
        width = 0
        for index in indices:
            start, end = columns[index : index + 2]
            local_columns[start:end] = np.arange(width, width + end - start)
            width += end - start
        local = matrix[local_rows].tocoo()
        mapped = local_columns[local.col]
        keep = mapped >= 0
        constraints = csc_matrix(
            (local.data[keep], (local.row[keep], mapped[keep])),
            shape=(len(local_rows), width),
        )
        fitted = _fit_opening_group(
            [problems[index] for index in indices],
            constraints,
            limits[local_rows],
            deadline,
            optimize=False,
        )
        if fitted is None:
            return None
        for index, mesh in zip(indices, fitted, strict=True):
            result[index] = mesh
    combined = np.concatenate([mesh.vertices[:, 2] for mesh in result])
    if np.max(matrix @ combined - maximum, initial=0.0) > 2e-6:
        return None
    return tuple(result)


def _road_height_basis(problem, spacing, corners):
    xyz = problem.surface.vertices
    free = np.ones(len(xyz), dtype=bool)
    free[problem.fixed] = False
    xy = xyz[:, :2] - xyz[:, :2].mean(axis=0)
    direction = np.linalg.eigh(xy.T @ xy)[1][:, ::-1][:, : len(spacing)]
    main = np.argmax(abs(direction), axis=0)
    chart = xy @ (direction * np.sign(direction[main, np.arange(len(spacing))]))
    station = (chart[free] - chart.min(axis=0)) / spacing
    lower = np.floor(station).astype(np.int64)
    fraction = station - lower
    controls = lower[:, None, :] + corners
    weights = np.where(corners, fraction[:, None, :], 1 - fraction[:, None, :])
    weights = weights.prod(axis=2).ravel()
    used = weights > 0
    nodes, indices = np.unique(
        controls.reshape(-1, len(spacing))[used], axis=0, return_inverse=True
    )
    rows = np.repeat(np.flatnonzero(free), len(corners))[used]
    basis = csc_matrix((weights[used], (rows, indices)), shape=(len(xyz), len(nodes)))
    base = np.full(len(xyz), np.median(xyz[:, 2]))
    base[problem.fixed] = xyz[problem.fixed, 2]
    return basis, base


def _compact_profile_baseline(problems, matrix, bounds, cones, validate, deadline):
    if matrix.shape[0] > COMPACT_PROFILE_ROW_LIMIT:
        return None
    deadline = min(deadline, monotonic() + COMPACT_PROFILE_TIME_LIMIT_S)
    for spacing, corners in (
        (COMPACT_PROFILE_SPACING_M, np.array([[0], [1]])),
        (COMPACT_CROSSFALL_SPACING_M, np.array([[0, 0], [1, 0], [0, 1], [1, 1]])),
    ):
        if (
            monotonic() >= deadline
            or len(corners) * matrix.nnz > COMPACT_PROFILE_NONZERO_LIMIT
        ):
            break
        bases, offsets = zip(
            *(_road_height_basis(problem, spacing, corners) for problem in problems),
            strict=True,
        )
        basis = block_diag(bases, format="csc")
        variables = basis.shape[1]
        if not 0 < variables <= COMPACT_PROFILE_VARIABLE_LIMIT:
            continue
        fitted = _fit_height_basis(
            basis,
            np.concatenate(offsets),
            matrix,
            bounds,
            cones,
            validate,
            deadline,
            compact=True,
        )
        if fitted is not None:
            return fitted
    return None


def _fit_height_basis(
    basis,
    base,
    matrix,
    bounds,
    cones,
    validate,
    deadline,
    *,
    objective=None,
    compact=False,
    adjustment=None,
):
    if not basis.shape[1]:
        return base if validate(base) else None
    if not compact:
        basis = csc_matrix(basis, dtype=float, copy=True)
        amplitude = abs(basis).max(axis=0).toarray().ravel()
        amplitude[amplitude == 0] = 1
        basis.data /= np.repeat(amplitude, np.diff(basis.indptr))

    def expand(controls):
        return base + basis @ controls

    reduced = matrix @ basis
    scale = 1 / np.maximum(
        abs(reduced).max(axis=1).toarray().ravel(), 1e-8 if compact else 1.0
    )
    reduced = reduced.multiply(scale[:, None]).tocsc()
    if compact:
        reduced.data = np.round(reduced.data, 12)
    if adjustment is not None:
        objective = (diags(adjustment, format="csc"), np.zeros(basis.shape[1]))
    elif objective is not None:
        cost, linear = objective
        symmetric = cost + cost.T - diags(cost.diagonal(), format="csc")
        objective = (
            triu(basis.T @ symmetric @ basis, format="csc"),
            np.asarray(basis.T @ (symmetric @ base + linear)),
        )
    result = solve_profile_heights(
        reduced,
        (bounds - matrix @ base) * scale,
        cones,
        np.zeros(basis.shape[1]),
        lambda controls: validate(expand(controls)),
        deadline,
        objective,
        prefer_objective=adjustment is not None,
    )
    return expand(result) if result is not None else None


def _fit_opening_group(
    problems,
    openings,
    maximum,
    deadline,
    *,
    optimize,
    prefer_objective=False,
    seams=None,
    bases=(),
    adjustment_weights=(),
):
    systems, bounds, cones = zip(*(p.constraints(0.0) for p in problems), strict=True)
    if seams is None:
        seams = csc_matrix((0, openings.shape[1]))
    matrix = vstack((block_diag(systems), openings, seams), format="csc")
    row_scale = 1 / np.maximum(abs(matrix).max(axis=1).toarray().ravel(), 1)
    offsets = np.cumsum([len(p.linear) for p in problems[:-1]])

    def valid(heights):
        return (
            np.max(openings @ heights - maximum, initial=0.0) <= CONTACT_TOLERANCE_M
            and np.max(abs(seams @ heights), initial=0.0) <= CONTACT_TOLERANCE_M
            and all(
                p.validate(z, 0.0)
                for p, z in zip(problems, np.split(heights, offsets), strict=True)
            )
        )

    objective = None
    if optimize and not adjustment_weights:
        cost = block_diag([p.objective for p in problems], format="csc")
        linear = np.concatenate([p.linear for p in problems])
        scale = 1 / max(1, np.percentile(cost.diagonal(), 95))
        objective = (cost * scale, linear * scale)
    matrix = matrix.multiply(row_scale[:, None]).tocsc()
    limits = (
        np.r_[np.concatenate(bounds), maximum, np.zeros(seams.shape[0])] * row_scale
    )
    cones = [cone for group in cones for cone in group]
    if len(maximum):
        cones.append(clarabel.NonnegativeConeT(len(maximum)))
    if seams.shape[0]:
        cones.append(clarabel.ZeroConeT(seams.shape[0]))
    initial = np.concatenate([p.surface.vertices[:, 2] for p in problems])
    if bases:
        blocks = tuple(
            eye(len(problem.linear), format="csc") if basis is None else basis
            for problem, basis in zip(problems, bases, strict=True)
        )
        adjustment = None
        if adjustment_weights:
            adjustment = np.concatenate(
                [
                    np.full(
                        block.shape[1],
                        (1.0 if weight is None else weight) / max(1, block.shape[1]),
                    )
                    for block, weight in zip(blocks, adjustment_weights, strict=True)
                ]
            )
        basis = block_diag(blocks, format="csc")
        heights = _fit_height_basis(
            basis,
            initial,
            matrix,
            limits,
            cones,
            valid,
            deadline,
            objective=objective,
            adjustment=adjustment,
        )
    elif (
        not optimize
        and len(initial) > COMPACT_PROFILE_VARIABLE_LIMIT
        and not valid(initial)
    ):
        heights = _compact_profile_baseline(
            problems, matrix, limits, cones, valid, deadline
        )
    else:
        heights = None
    if heights is None and not bases:
        heights = solve_profile_heights(
            matrix,
            limits,
            cones,
            initial,
            valid,
            deadline,
            objective,
            prefer_objective=prefer_objective,
        )
    if heights is None:
        return None
    return tuple(
        Mesh(np.c_[p.surface.vertices[:, :2], z], p.surface.triangles)
        for p, z in zip(problems, np.split(heights, offsets), strict=True)
    )
