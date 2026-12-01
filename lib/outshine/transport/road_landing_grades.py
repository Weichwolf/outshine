"""Fit full-width receiving roads and their adjoining ground."""

from collections import defaultdict

import clarabel
import numpy as np
import shapely
from scipy.sparse import csc_matrix, diags, vstack

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import at_grade_width, route_area

from .bridge_approach import APPROACH_REACH
from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import _gradient_matrix, _gradient_weights
from .road_grades import GRADE_BUDGET, GRADE_LIMITS, SHOULDER_GRADE

LANDING_MESH_SPACING_M = 1.5
ROAD_CROSSFALL = 0.045
LOCAL_ROAD_CROSSFALL = 0.10
CONTACT_TOLERANCE_M = 2e-6
# Micron-snapped mesh boundaries can create these contact slivers.
CONTACT_AREA_M2 = 1e-7


def _receiving_network(links, context):
    roads = {
        shapely.normalize(axis): (axis, width, GRADE_LIMITS.get(tags.get("class")))
        for axis, tags in context
        if axis.geom_type == "LineString"
        and (width := at_grade_width(tags)) is not None
    }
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
    for axis, _, _ in primary.values():
        previous = shapely.normalize(axis)
        at = axis.coords[-1]
        reach = APPROACH_REACH
        while reach > 0:
            exits = [key for key in endpoints[at] if key != previous]
            new = [key for key in exits if key not in selected]
            selected.update((key, roads[key]) for key in new)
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
    return primary, selected, roads


def _line_parts(shape):
    return tuple(
        part for part in shapely.get_parts(shape) if part.geom_type == "LineString"
    )


def _landing_mesh(patch, footprints, axes, ground, origin):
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
        nearest = shapely.STRtree(segments).nearest(shapely.point_on_surface(corners))
        directions = np.r_[directions, directions[nearest]]
        bands = np.r_[bands, corners]
    return bands, directions


def _grade_rows(faces, gradients, prior, index, roads):
    points = faces.max() + 1
    rows, caps = [], []
    needs_fit = False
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
        bounds = np.tile(
            [limit, ROAD_CROSSFALL if limit <= 0.085 else LOCAL_ROAD_CROSSFALL],
            (len(face), 1),
        )
        if strict:
            needs_fit |= bool(np.any(actual > bounds + 1e-7))
        else:
            bounds = np.maximum(actual, bounds)
        direct = np.einsum("fki,fij->fkj", frame, gradients[face])
        rows.append(_gradient_matrix(faces[face], direct, points)[:, :points])
        caps.append(bounds.ravel())
    if not needs_fit:
        return None
    shoulder = np.repeat(np.maximum(np.linalg.norm(prior, axis=1), SHOULDER_GRADE), 2)
    rows.append(_gradient_matrix(faces, gradients, points)[:, :points])
    return vstack(rows, format="csc"), np.concatenate([*caps, shoulder])


def _fit_heights(mesh, matrix, bounds, pins, areas):
    count = len(mesh.vertices)
    datum = np.median(mesh.vertices[:, 2])
    target = mesh.vertices[:, 2] - datum
    equality = csc_matrix(
        (np.ones(len(pins)), (np.arange(len(pins)), pins)), shape=(len(pins), count)
    )
    constraints = vstack((matrix, -matrix, equality), format="csc")
    limits = np.r_[bounds, bounds, target[pins]]
    scale = 1 / np.maximum(abs(constraints).max(axis=1).toarray().ravel(), 1)
    weights = np.maximum(
        1e-3,
        np.bincount(mesh.triangles.ravel(), np.repeat(areas / 3, 3), minlength=count),
    )
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.max_iter = GRADE_BUDGET.max_iterations
    settings.time_limit = GRADE_BUDGET.time_limit_s
    settings.tol_feas = 1e-9
    result = clarabel.DefaultSolver(
        diags(weights, format="csc"),
        -weights * target,
        constraints.multiply(scale[:, None]).tocsc(),
        limits * scale,
        [clarabel.NonnegativeConeT(2 * matrix.shape[0]), clarabel.ZeroConeT(len(pins))],
        settings,
    ).solve()
    heights = np.asarray(result.x)
    if heights.shape != target.shape or not np.isfinite(heights).all():
        return None
    heights[pins] = target[pins]
    if np.max(np.abs(matrix @ heights) - bounds) > 1e-7:
        return None
    return Mesh(np.c_[mesh.vertices[:, :2], heights + datum], mesh.triangles)


def fit_landing_grades(links, context, ground_for, protected):
    primary, routes, context = _receiving_network(links, context)
    road_rows = [
        (axis, width, limit, route_area(axis, width), key in primary)
        for key, (axis, width, limit) in routes.items()
    ]
    receiving = shapely.union_all(
        [area for _, _, _, area, strict in road_rows if strict]
    )
    influence = receiving.buffer(APPROACH_REACH)
    shoulder = max(link.ground_width for link in links)
    area = shapely.union_all([row[3] for row in road_rows]).buffer(
        shoulder, quad_segs=2
    )
    area = area.intersection(influence)
    reserves = [
        route_area(axis, width)
        for key, (axis, width, _) in context.items()
        if key not in routes and axis.dwithin(area, width / 2)
    ]
    area = area.difference(shapely.union_all([*protected, *reserves]))
    if area.is_empty or receiving.difference(area).area > 1e-6:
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
    ground = ground_for(shapely.union_all([area, *(link.footprint for link in links)]))
    if ground is None or area.difference(ground.extent).area > 1e-6:
        return None
    origin = np.asarray(min(axis.coords[0] for axis, _, _ in primary.values()))
    mesh = _landing_mesh(
        area,
        [row[3] for row in road_rows],
        [row[0] for row in road_rows],
        ground,
        origin,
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
    system = _grade_rows(faces, weights, prior, index, road_rows)
    if system is None:
        return None
    pins = np.flatnonzero(
        shapely.dwithin(
            shapely.points(vertices[:, :2]), area.boundary, CONTACT_TOLERANCE_M
        )
    )
    if not len(pins):
        return None
    fitted = _fit_heights(mesh, *system, pins, shapely.area(panels))
    if fitted is None:
        return None
    return ground, BridgeJunction(footprint, fitted)
