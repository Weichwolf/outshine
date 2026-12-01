"""Limit the change of road grade across a fitted bridge-to-ground join."""

import clarabel
import numpy as np
import shapely
from scipy.sparse import block_diag, csc_matrix, diags, hstack, triu, vstack
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import triangle_weights

from .bridge_passages import GRADE_CHANGE_PER_M
from .road_bridges import APPROACH_SLOPE_SAMPLE_M
from .road_grades import GRADE_BUDGET

TOLERANCE_M = 2e-6
GRADE_TOLERANCE = 1e-7
TRACKS_PER_SIDE = 10


def _surface_index(mesh):
    return shapely.STRtree(shapely.polygons(mesh.vertices[mesh.triangles, :2]))


def _intersection_points(path, index):
    faces = index.query(path, "intersects")
    return shapely.get_coordinates(shapely.intersection(path, index.geometries[faces]))


def _sample_weights(mesh, index, xy):
    points = shapely.points(xy)
    faces = index.nearest(points)
    if not shapely.dwithin(points, index.geometries[faces], TOLERANCE_M).all():
        return None
    vertices = mesh.triangles[faces]
    return vertices, triangle_weights(mesh.vertices[vertices, :2], xy)


def _curvature_part(mesh, index, xy, selected, count):
    samples = _sample_weights(mesh, index, xy[selected])
    if samples is None:
        return None
    nodes, weights = samples
    stations = np.flatnonzero(selected)
    weights *= np.array([1, -2, 1])[stations % 3, None] / APPROACH_SLOPE_SAMPLE_M**2
    return csc_matrix(
        (weights.ravel(), (np.repeat(stations // 3, 3), nodes.ravel())),
        shape=(count, len(mesh.vertices)),
    )


def _join_curvature(link, terrain, ground_index, deck):
    step = APPROACH_SLOPE_SAMPLE_M
    deck_index = _surface_index(deck)
    width = min(link.width, link.ground_width)
    station = link.course.project(shapely.Point(link.ground_axis.coords[0]))
    reach = 2 * step + width
    approach = substring(link.course, station - reach, station + reach)
    if approach.geom_type != "LineString":
        return
    tracks = np.arange(-TRACKS_PER_SIDE, TRACKS_PER_SIDE + 1) / TRACKS_PER_SIDE
    for offset in width * 0.45 * tracks:
        try:
            path = shapely.offset_curve(approach, offset, join_style="mitre")
        except shapely.GEOSException:
            continue
        if path.geom_type != "LineString":
            continue
        crossing = path.intersection(link.ground_edge)
        if crossing.geom_type != "Point" or crossing.is_empty:
            continue
        station = path.project(crossing)
        if min(station, path.length - station) < 2 * step:
            continue
        path = substring(path, station - 2 * step, station + 2 * step)
        cuts = np.concatenate(
            (
                shapely.get_coordinates(path),
                _intersection_points(path, ground_index),
                _intersection_points(path, deck_index),
            )
        )
        breaks = shapely.line_locate_point(path, shapely.points(cuts))
        # The moving difference is affine between shifted mesh crossings.
        shifted = (breaks[:, None] + [-step, 0, step]).round(7)
        centres = np.unique(
            np.r_[step, 3 * step, np.clip(shifted, step, 3 * step).ravel()]
        )
        samples = (centres[:, None] + [-step, 0, step]).ravel()
        xy = shapely.get_coordinates(shapely.line_interpolate_point(path, samples))
        on_ground = samples >= 2 * step - 1e-7
        soil = _curvature_part(terrain, ground_index, xy, on_ground, len(centres))
        slab = _curvature_part(deck, deck_index, xy, ~on_ground, len(centres))
        if soil is not None and slab is not None:
            yield soil, slab


def _terrain_free(terrain, ground_index, links, fixed, reach):
    feet = shapely.union_all([link.footprint for link in links])
    seam = shapely.union_all([link.ground_edge for link in links])
    faces = ground_index.query(feet, "intersects")
    panels = ground_index.geometries[faces]
    locked = shapely.area(shapely.intersection(panels, feet)) > 1e-7
    near = shapely.dwithin(shapely.points(terrain.vertices[:, :2]), seam, reach)
    near[terrain.triangles[faces[locked]]] = False
    near[fixed] = False
    return near


def _limit_curvature(heights, curvature, grades, limits, cost, free):
    initial = curvature @ heights
    if np.max(abs(initial)) <= GRADE_CHANGE_PER_M + GRADE_TOLERANCE:
        return None
    full = vstack((grades, curvature, -curvature), format="csc")
    limits = np.r_[limits, np.full(2 * len(initial), GRADE_CHANGE_PER_M)]
    local = full[:, free].tocsr()
    active = np.diff(local.indptr) > 0
    residual = limits - full @ heights
    if not active.any() or np.min(residual[~active], initial=0) < -GRADE_TOLERANCE:
        return None
    matrix = local[active].tocsc()
    scale = 1 / np.maximum(abs(matrix).max(axis=1).toarray().ravel(), 1)
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.max_iter = GRADE_BUDGET.max_iterations
    settings.time_limit = GRADE_BUDGET.time_limit_s
    settings.tol_feas = 1e-9
    settings.tol_gap_abs = 1e-8
    result = clarabel.DefaultSolver(
        triu(cost[free][:, free], format="csc"),
        np.zeros(len(free)),
        matrix.multiply(scale[:, None]).tocsc(),
        residual[active] * scale,
        [clarabel.NonnegativeConeT(matrix.shape[0])],
        settings,
    ).solve()
    delta = np.asarray(result.x)
    if delta.shape != free.shape or not np.isfinite(delta).all():
        return None
    fitted = heights.copy()
    fitted[free] += delta
    return fitted if np.max(full @ fitted - limits) <= GRADE_TOLERANCE else None


def _stable_contact(terrain, index, fitted, links):
    delta = fitted.vertices[:, 2] - terrain.vertices[:, 2]
    for link in links:
        points = _intersection_points(link.ground_edge, index)
        if not len(points):
            return False
        samples = _sample_weights(terrain, index, points)
        if samples is None:
            return False
        nodes, weights = samples
        if np.max(abs((weights * delta[nodes]).sum(axis=1))) > TOLERANCE_M:
            return False
    return True


def fit_landing_profiles(terrain, grade, decks, reach):
    ground_index = _surface_index(terrain)
    links, tops, problems = zip(*decks, strict=True)
    counts = [len(top.vertices) for top in tops]
    curvature = []
    for i, (link, top) in enumerate(zip(links, tops, strict=True)):
        paths = tuple(_join_curvature(link, terrain, ground_index, top))
        if paths:
            soil = vstack([p[0] for p in paths], format="csc")
            blocks = [csc_matrix((soil.shape[0], n)) for n in counts]
            blocks[i] = vstack([p[1] for p in paths], format="csc")
            curvature.append(hstack((soil, *blocks), format="csc"))
    if not curvature:
        return None
    free = [_terrain_free(terrain, ground_index, links, grade.pins, reach)]
    for link, top, problem in decks:
        nearby = shapely.dwithin(
            shapely.points(top.vertices[:, :2]), link.ground_edge, reach
        )
        nearby[problem.fixed] = False
        free.append(nearby)
    surfaces = (terrain, *tops)
    heights = _limit_curvature(
        np.concatenate([surface.vertices[:, 2] for surface in surfaces]),
        vstack(curvature, format="csc"),
        block_diag(
            [
                vstack((grade.gradients, -grade.gradients)),
                *(p.grades_and_clearance for p in problems),
            ],
            format="csc",
        ),
        np.r_[grade.limits, grade.limits, *[p.limits for p in problems]],
        block_diag(
            [diags(grade.weights), *(0.1 * p.objective for p in problems)], format="csc"
        ),
        np.flatnonzero(np.concatenate(free)),
    )
    if heights is None:
        return None
    new = [
        Mesh(np.c_[surface.vertices[:, :2], z], surface.triangles)
        for surface, z in zip(
            surfaces,
            np.split(heights, np.cumsum([len(mask) for mask in free[:-1]])),
            strict=True,
        )
    ]
    return new if _stable_contact(terrain, ground_index, new[0], links) else None
