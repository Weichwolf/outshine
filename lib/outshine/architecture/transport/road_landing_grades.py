"""Fit full-width receiving roads and their adjoining ground."""

from collections import defaultdict
from dataclasses import dataclass
from enum import Enum, auto

import clarabel
import numpy as np
import shapely
from scipy.sparse import csc_matrix, diags, vstack

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    at_grade_width,
    carriageway_material,
    route_area,
)

from .bridge_approach import APPROACH_REACH
from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import (
    _gradient_matrix,
    _gradient_weights,
    fit_height_adjustment,
    surface_bends,
)
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .road_grades import GRADE_BUDGET, GRADE_LIMITS, SHOULDER_GRADE
from .route_graph import _attributes

LANDING_MESH_SPACING_M = 1.5
ROAD_CROSSFALL = 0.045
LOCAL_ROAD_CROSSFALL = 0.10
CONTACT_TOLERANCE_M = 2e-6
# Micron-snapped mesh boundaries can create these contact slivers.
CONTACT_AREA_M2 = 1e-7
SHOULDER_BLEND_REACH_M = 8.0
PAVEMENT_EDGE_MARGIN_M = 0.10


class WalkGrade(Enum):
    CROSSING = auto()
    CONNECTED = auto()
    APPROACH = auto()
    LANDING = auto()
    TURN = auto()


@dataclass(frozen=True)
class JunctionGrade:
    point: shapely.Point
    routes: tuple
    core_m: float
    taper_m: float
    shoulder_m: float


@dataclass(frozen=True, slots=True)
class LandingGrade:
    gradients: csc_matrix
    limits: np.ndarray
    pins: np.ndarray
    weights: np.ndarray


def _junction_grade(at, keys, ways, roads):
    incoming = 0
    for key in keys:
        if key not in ways:
            return None
        axis, tags = ways[key]
        traffic = _attributes(tags)
        if (
            "motor" not in traffic.public_modes
            or len(traffic.directions) != 1
            or carriageway_material(tags) != "road"
        ):
            return None
        incoming += int(at == axis.coords[-1 if traffic.directions[0] == 1 else 0])
    if incoming not in (1, 2):
        return None
    width = max(roads[key][1] for key in keys)
    shortest = min(roads[key][0].length for key in keys)
    if incoming == 2:
        core = min(3 * width, shortest - width)
    else:
        core = min(2 * width, shortest / 2 - LANDING_MESH_SPACING_M)
    if core < width:
        return None
    return JunctionGrade(
        shapely.Point(at),
        tuple(keys),
        core,
        2 * width,
        2 * width + LANDING_MESH_SPACING_M,
    )


def _receiving_network(links, context):
    ways, roads = {}, {}
    for axis, tags in context:
        width = at_grade_width(tags)
        if axis.geom_type != "LineString" or axis.length <= 1e-7 or width is None:
            continue
        key = shapely.normalize(axis)
        ways[key] = axis, tags
        roads[key] = axis, width, GRADE_LIMITS.get(tags.get("class"))
    primary = {
        shapely.normalize(link.ground_axis): (
            link.ground_axis,
            link.ground_width,
            GRADE_LIMITS[link.tags["class"]],
        )
        for link in links
    }
    roads.update(primary)
    endpoints = defaultdict(list)
    for key, (axis, _, limit) in roads.items():
        if limit is not None:
            endpoints[axis.coords[0]].append(key)
            endpoints[axis.coords[-1]].append(key)

    selected = dict(primary)
    junctions = {}
    for axis, _, _ in primary.values():
        previous = shapely.normalize(axis)
        at = axis.coords[-1]
        reach = APPROACH_REACH
        while reach > 0:
            exits = [key for key in endpoints[at] if key != previous]
            new = [key for key in exits if key not in selected]
            selected.update((key, roads[key]) for key in new)
            if len(exits) == 2 and at not in junctions:
                junction = _junction_grade(at, [previous, *exits], ways, roads)
                if junction is not None:
                    junctions[at] = junction
            if len(exits) != 1 or not new:
                break
            (previous,) = new
            continuation = roads[previous][0]
            at = (
                continuation.coords[-1]
                if continuation.coords[0] == at
                else continuation.coords[0]
            )
            reach -= continuation.length
    return primary, selected, roads, tuple(junctions.values())


def _line_parts(shape):
    return tuple(
        part for part in shapely.get_parts(shape) if part.geom_type == "LineString"
    )


def _landing_mesh(patch, footprints, axes, ground, origin, pads):
    seam = ground.index.query(patch.boundary, "intersects")
    edges = shapely.union_all(shapely.boundary(ground.index.geometries[seam]))
    breaks = [
        *_line_parts(edges.intersection(patch)),
        *(
            line
            for footprint, axis in zip(footprints, axes, strict=True)
            for line in _line_parts(footprint.boundary.union(axis).intersection(patch))
        ),
    ]
    if pads is not None:
        breaks.extend(pads.breaks)
    return patch_mesh(
        patch,
        ground.height,
        origin,
        LANDING_MESH_SPACING_M,
        breaks=breaks,
    )


def _road_bands(axis, width, footprint):
    xy = shapely.get_coordinates(axis)
    steps = np.diff(xy, axis=0)
    lengths = np.linalg.norm(steps, axis=1)
    used = lengths > 1e-7
    directions = steps[used] / lengths[used, None]
    segments = shapely.linestrings(np.stack((xy[:-1], xy[1:]), axis=1)[used])
    bands = shapely.buffer(segments, width / 2, cap_style="flat")
    corners = shapely.get_parts(footprint.difference(shapely.union_all(bands)))
    corners = corners[shapely.area(corners) > CONTACT_AREA_M2]
    if len(corners):
        # Both legs share the outer wedge at a bend. Apply both frames
        # there so a tie in the spatial index cannot choose the grade.
        part, nearest = shapely.STRtree(segments).query_nearest(
            shapely.point_on_surface(corners)
        )
        directions = np.r_[directions, directions[nearest]]
        bands = np.r_[bands, corners[part]]
    return bands, directions


def _approach_bounds(actual, limit, lateral, width, panels, boundary, crossing):
    # Never carry a steep crossfall from one face to another.
    bounds = np.maximum(actual, [limit, lateral])
    peak = bounds[:, 0].max()
    if crossing is None:
        bounds[:, 0] = peak
        return bounds

    # Rejoin local relief within one width of fixed terrain. At a landing
    # between two approaches, allow up to one grade of adjustment per side
    # while retaining the original longitudinal peak as an upper bound.
    rim = shapely.dwithin(panels, boundary, width)
    near = shapely.dwithin(panels, crossing, width)
    bounds[:, 0] = np.minimum(peak, bounds[:, 0] + near * (2 * limit))
    bounds[~rim] = (limit, CROSSING_CROSSFALL)
    return bounds


def _grade_rows(
    faces,
    gradients,
    prior,
    index,
    roads,
    junctions,
    *,
    boundary,
    crossfall=None,
    shoulder_grade=SHOULDER_GRADE,
):
    points = faces.max() + 1
    rows, caps = [], []
    needs_fit = False
    crossing = next((q for q, *_, mode in roads if mode is WalkGrade.CROSSING), None)
    for axis, width, limit, footprint, strict in roads:
        bands, directions = _road_bands(axis, width, footprint)
        lane, face = index.query(bands, "intersects")
        hit = (
            shapely.area(shapely.intersection(bands[lane], index.geometries[face]))
            > CONTACT_AREA_M2
        )
        lane, face = lane[hit], face[hit]
        if not len(face):
            continue
        forward = directions[lane]
        frame = np.stack((forward, forward[:, ::-1] * [1, -1]), axis=1)
        actual = np.abs(np.einsum("fki,fi->fk", frame, prior[face]))
        lateral = (
            CROSSING_CROSSFALL
            if strict in (WalkGrade.CROSSING, WalkGrade.TURN)
            else crossfall
        )
        if lateral is None:
            lateral = ROAD_CROSSFALL if limit <= 0.085 else LOCAL_ROAD_CROSSFALL
        bounds = np.tile([limit, lateral], (len(face), 1))
        if strict in (WalkGrade.CONNECTED, WalkGrade.APPROACH):
            bounds = _approach_bounds(
                actual,
                limit,
                lateral,
                width,
                index.geometries[face],
                boundary,
                crossing if strict is WalkGrade.CONNECTED else None,
            )
        elif not strict:
            key = shapely.normalize(axis)
            transitions = [
                np.clip(
                    (shapely.distance(index.geometries[face], j.point) - j.core_m)
                    / j.taper_m,
                    0,
                    1,
                )
                for j in junctions
                if key in j.routes
            ]
            if transitions:
                t = np.minimum.reduce(transitions)
                blend = t * t * (3 - 2 * t)
                bounds[:, 1] = ROAD_CROSSFALL + blend * (bounds[:, 1] - ROAD_CROSSFALL)
                bounds += blend[:, None] * np.maximum(actual - bounds, 0)
            else:
                bounds = np.maximum(actual, bounds)
        needs_fit |= bool(np.any(actual > bounds + 1e-7))
        direct = np.einsum("fki,fij->fkj", frame, gradients[face])
        rows.append(_gradient_matrix(faces[face], direct, points)[:, :points])
        caps.append(bounds.ravel())
    if not needs_fit:
        return None
    shoulder = np.repeat(np.maximum(np.linalg.norm(prior, axis=1), shoulder_grade), 2)
    rows.append(_gradient_matrix(faces, gradients, points)[:, :points])
    return vstack(rows, format="csc"), np.concatenate([*caps, shoulder])


def _fit_heights(mesh, grade):
    count = len(mesh.vertices)
    datum = np.median(mesh.vertices[:, 2])
    target = mesh.vertices[:, 2] - datum
    matrix, bounds, pins, weights = (
        grade.gradients,
        grade.limits,
        grade.pins,
        grade.weights,
    )
    equality = csc_matrix(
        (np.ones(len(pins)), (np.arange(len(pins)), pins)), shape=(len(pins), count)
    )
    constraints = vstack((matrix, -matrix, equality), format="csc")
    limits = np.r_[bounds, bounds, target[pins]]
    scale = 1 / np.maximum(abs(constraints).max(axis=1).toarray().ravel(), 1)
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.max_iter = GRADE_BUDGET.max_iterations
    settings.time_limit = GRADE_BUDGET.time_limit_s
    settings.tol_feas = 1e-9
    solver = clarabel.DefaultSolver(
        diags(weights, format="csc"),
        -weights * target,
        constraints.multiply(scale[:, None]).tocsc(),
        limits * scale,
        [clarabel.NonnegativeConeT(2 * matrix.shape[0]), clarabel.ZeroConeT(len(pins))],
        settings,
    )
    for retry in (False, True):
        if retry:
            # Row scaling can hide a slope error on short triangle edges.
            settings.tol_feas = settings.tol_gap_abs = settings.tol_gap_rel = 1e-11
            solver.update(settings=settings)
        result = solver.solve()
        heights = np.asarray(result.x)
        if heights.shape != target.shape or not np.isfinite(heights).all():
            return None
        heights[pins] = target[pins]
        if np.max(np.abs(matrix @ heights) - bounds) <= 1e-7:
            return Mesh(np.c_[mesh.vertices[:, :2], heights + datum], mesh.triangles)
        if result.status != clarabel.SolverStatus.Solved:
            break
    return None


def landing_grade_candidates(links, context, ground_for, protected):
    primary, routes, context, junctions = _receiving_network(links, context)
    road_rows = [
        (axis, width, limit, route_area(axis, width), key in primary)
        for key, (axis, width, limit) in routes.items()
    ]
    receiving = shapely.union_all([row[3] for row in road_rows if row[4]])
    pavement = shapely.union_all([row[3] for row in road_rows])
    shoulder = max(link.ground_width for link in links)
    area = pavement.buffer(shoulder, quad_segs=2).intersection(
        receiving.buffer(APPROACH_REACH)
    )
    for active in (junctions, ()) if junctions else ((),):
        target, domain = receiving, area
        if active:
            target = receiving.union(
                shapely.union_all(
                    [
                        route_area(routes[key][0], routes[key][1]).intersection(
                            j.point.buffer(j.core_m)
                        )
                        for j in active
                        for key in j.routes
                    ]
                )
            )
            domain = area.union(
                shapely.union_all(
                    [
                        pavement.buffer(j.shoulder_m, quad_segs=2).intersection(
                            j.point.buffer(j.core_m + j.taper_m + j.shoulder_m)
                        )
                        for j in active
                    ]
                )
            )
        try:
            fitted = _fit_region(
                links,
                ground_for,
                protected,
                routes,
                context,
                road_rows,
                target,
                domain,
                active,
            )
        except (ValueError, shapely.GEOSException):
            continue
        if fitted is not None:
            yield fitted


def _fit_region(
    links, ground_for, protected, routes, context, road_rows, target, area, junctions
):
    reserves = [
        route_area(axis, width)
        for key, (axis, width, _) in context.items()
        if key not in routes and axis.dwithin(area, width / 2)
    ]
    area = area.difference(shapely.union_all([*protected, *reserves]))
    if area.is_empty or target.difference(area).area > 1e-6:
        return None
    ground = ground_for(shapely.union_all([area, *(link.footprint for link in links)]))
    if ground is None:
        return None
    origin = np.asarray(
        min(axis.coords[0] for axis, _, _, _, strict in road_rows if strict)
    )
    fitted = fit_ground_profile(ground, area, road_rows, origin, junctions=junctions)
    if fitted is None:
        return None
    patch, grade = fitted
    return ground, patch, grade


def fit_ground_profile(
    ground,
    area,
    road_rows,
    origin,
    *,
    junctions=(),
    pads=None,
    crossfall=None,
    shoulder_grade=SHOULDER_GRADE,
):
    if area.is_empty or area.difference(ground.extent).area > 1e-6:
        return None
    columns, rows = (
        np.ceil(
            np.ptp(np.asarray(area.bounds).reshape(2, 2), axis=0)
            / LANDING_MESH_SPACING_M
        )
        + 2
    )
    if 2 * columns * rows > GRADE_BUDGET.max_faces:
        return None
    mesh = _landing_mesh(
        area,
        [row[3] for row in road_rows],
        [row[0] for row in road_rows],
        ground,
        origin,
        pads,
    )
    if (
        len(mesh.triangles) > GRADE_BUDGET.max_faces
        or len(mesh.vertices) > GRADE_BUDGET.max_vertices
    ):
        return None
    vertices, faces = mesh.vertices, mesh.triangles
    panels = shapely.polygons(vertices[faces, :2])
    if not shapely.coverage_is_valid(panels):
        return None
    footprint = shapely.coverage_union_all(panels)
    if footprint.symmetric_difference(area).area > area.length * CONTACT_TOLERANCE_M:
        return None
    index = shapely.STRtree(panels)
    weights = _gradient_weights(vertices[:, :2], faces)
    prior = np.einsum("fij,fj->fi", weights, vertices[faces, 2])
    system = _grade_rows(
        faces,
        weights,
        prior,
        index,
        road_rows,
        junctions,
        boundary=area.boundary,
        crossfall=crossfall,
        shoulder_grade=shoulder_grade,
    )
    if system is None:
        return None
    if pads is not None:
        # During a turn any direction can become transverse. Bound the
        # gradient norm by an inscribed regular polygon of feasible slopes.
        _, hit = index.query(pads.centres, "dwithin", distance=pads.radius)
        hit = np.unique(hit)
        angles = np.arange(8) * np.pi / 8
        directions = np.column_stack((np.cos(angles), np.sin(angles)))
        matrix = _gradient_matrix(faces[hit], directions @ weights[hit], len(vertices))[
            :, : len(vertices)
        ]
        limits = np.full(matrix.shape[0], CROSSING_CROSSFALL * np.cos(np.pi / 16))
        system = vstack((system[0], matrix), format="csc"), np.r_[system[1], limits]
    pins = np.flatnonzero(
        shapely.dwithin(
            shapely.points(vertices[:, :2]), area.boundary, CONTACT_TOLERANCE_M
        )
    )
    if not len(pins):
        return None
    weights = np.maximum(
        1e-3,
        np.bincount(
            faces.ravel(),
            np.repeat(shapely.area(panels) / 3, 3),
            minlength=len(vertices),
        ),
    )
    grade = LandingGrade(*system, pins, weights)
    fitted = _fit_heights(mesh, grade)
    if fitted is None:
        return None
    return BridgeJunction(footprint, fitted), grade


def smooth_landing_shoulders(mesh, ground, grade, protected, *, match_boundary=False):
    xy, heights = mesh.vertices[:, :2], mesh.vertices[:, 2]
    correction = heights - ground(xy)
    points = shapely.points(xy)
    edited = abs(correction) > 0.02 * LANDING_MESH_SPACING_M
    if not edited.any():
        return mesh
    sites, _ = shapely.STRtree(points[edited]).query_nearest(
        points, max_distance=SHOULDER_BLEND_REACH_M, all_matches=False
    )
    active = np.zeros(len(xy), dtype=bool)
    active[sites] = True
    faces = mesh.triangles
    panels = shapely.polygons(xy[faces])
    area = shapely.union_all(protected).buffer(PAVEMENT_EDGE_MARGIN_M)
    shapely.prepare(area)
    active[faces[shapely.intersects(area, panels)]] = False
    active[grade.pins] = False
    free = np.flatnonzero(active)
    if not len(free):
        return mesh
    bend = surface_bends(
        xy,
        faces,
        xy[faces].mean(axis=1),
        _gradient_weights(xy, faces),
        weight=(2 * LANDING_MESH_SPACING_M) ** 4,
        match_boundary=match_boundary,
    )
    penalty = bend.T @ bend
    fitted = fit_height_adjustment(
        heights,
        vstack((grade.gradients, -grade.gradients), format="csc"),
        np.tile(grade.limits, 2),
        diags(grade.weights, format="csc") + penalty,
        free,
        (penalty @ correction)[free],
        GRADE_BUDGET,
    )
    if fitted is None:
        return mesh
    return Mesh(np.c_[xy, fitted], faces)
