"""Limit changes of road grade at bridge joins."""

import numpy as np
import shapely
from scipy.sparse import block_diag, csc_matrix, diags, hstack, vstack
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import triangle_weights

from .bridge_passages import GRADE_CHANGE_PER_M
from .heights import fit_height_adjustment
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


def _join_tracks(course, edge, endpoint, width):
    step = APPROACH_SLOPE_SAMPLE_M
    station = course.project(shapely.Point(endpoint))
    reach = 2 * step + width
    approach = substring(course, max(0.0, station - reach), station + reach)
    if approach.geom_type != "LineString":
        return
    tracks = np.arange(-TRACKS_PER_SIDE, TRACKS_PER_SIDE + 1) / TRACKS_PER_SIDE
    for offset in width * 0.45 * tracks:
        try:
            path = shapely.offset_curve(approach, offset, join_style="mitre")
        except shapely.GEOSException:
            continue
        if path.geom_type != "LineString" or not path.is_simple:
            continue
        crossing = path.intersection(edge)
        if crossing.geom_type != "Point" or crossing.is_empty:
            continue
        station = path.project(crossing)
        if min(station, path.length - station) < step:
            continue
        start = max(0.0, station - 2 * step)
        yield substring(path, start, station + 2 * step), station - start


def _join_samples(path, contact, *indices):
    step = APPROACH_SLOPE_SAMPLE_M
    cuts = np.concatenate(
        (
            shapely.get_coordinates(path),
            *(_intersection_points(path, i) for i in indices),
        )
    )
    breaks = shapely.line_locate_point(path, shapely.points(cuts))
    # The moving difference is affine between shifted mesh crossings.
    shifted = (breaks[:, None] + [-step, 0, step]).round(7)
    first = max(step, contact - step)
    last = min(path.length - step, contact + step)
    centres = np.unique(
        np.r_[first, contact, last, np.clip(shifted, first, last).ravel()]
    )
    samples = (centres[:, None] + [-step, 0, step]).ravel()
    xy = shapely.get_coordinates(shapely.line_interpolate_point(path, samples))
    return xy, samples >= contact - 1e-7, len(centres)


def _join_curvature(link, terrain, ground_index, deck):
    deck_index = _surface_index(deck)
    for path, contact in _join_tracks(
        link.course,
        link.ground_edge,
        link.ground_axis.coords[0],
        min(link.width, link.ground_width),
    ):
        xy, on_ground, count = _join_samples(path, contact, ground_index, deck_index)
        soil = _curvature_part(terrain, ground_index, xy, on_ground, count)
        slab = _curvature_part(deck, deck_index, xy, ~on_ground, count)
        if soil is not None and slab is not None:
            yield soil, slab


def fixed_join_curvature(course, edge, endpoint, width, top, height, valid_track):
    index = _surface_index(top)
    step = APPROACH_SLOPE_SAMPLE_M
    for path, contact in _join_tracks(course, edge, endpoint, width):
        if not valid_track(substring(path, 0, contact)):
            continue
        xy, on_link, count = _join_samples(path, contact, index)
        rows = _curvature_part(top, index, xy, on_link, count)
        if rows is not None:
            fixed = np.zeros(len(xy))
            fixed[~on_link] = height(xy[~on_link])
            bias = np.diff(fixed.reshape(-1, 3), n=2, axis=1).ravel() / step**2
            yield rows, bias


def parent_join_curvature(link, parent, top):
    paved = parent.pavement.union(link.deck_fill).buffer(TOLERANCE_M)
    shapely.prepare(paved)

    def valid_track(track):
        if not paved.covers(track) or any(
            shore.footprint.intersects(track) for shore in parent.shore_approaches
        ):
            return False
        if (span := parent.deck_grade) is not None:
            station = (shapely.get_coordinates(track) - span.origin) @ span.direction
            if station.max() > 0 and station.min() < span.transition:
                return False
        return True

    return fixed_join_curvature(
        link.course,
        link.deck_edge,
        link.axis.coords[0],
        link.width,
        top,
        parent.height,
        valid_track,
    )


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
    return fit_height_adjustment(
        heights, full, limits, cost, free, np.zeros(len(free)), GRADE_BUDGET
    )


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
