"""Sample continuous road profiles through a fixed or fitted surface join."""

from itertools import pairwise

import numpy as np
import shapely
from scipy.sparse import csc_matrix
from shapely.ops import substring

from outshine.geometry.surface_overlay import face_height, triangle_weights

APPROACH_SLOPE_SAMPLE_M = 2.0
GRADE_CHANGE_PER_M = 0.006
TOLERANCE_M = 2e-6
TRACKS_PER_SIDE = 10


def surface_index(mesh):
    return shapely.STRtree(shapely.polygons(mesh.vertices[mesh.triangles, :2]))


def _covers_segment(pieces, origin, unit, length):
    parts = shapely.get_parts(pieces)
    points, owners = shapely.get_coordinates(parts, return_index=True)
    if not len(points):
        return False
    distance = (points - origin) @ unit
    left = np.full(len(parts), np.inf)
    right = np.full(len(parts), -np.inf)
    np.minimum.at(left, owners, distance)
    np.maximum.at(right, owners, distance)
    nonempty = np.flatnonzero(np.isfinite(left))
    order = nonempty[np.argsort(left[nonempty])]
    left, right = left[order], right[order]
    reach = np.maximum.accumulate(right)
    return bool(
        left[0] <= TOLERANCE_M
        and reach[-1] >= length - TOLERANCE_M
        and np.all(left[1:] - reach[:-1] <= 2 * TOLERANCE_M)
    )


def pavement_edge_profile(mesh, index, edge):
    length = edge.length
    if length <= 0:
        return None
    origin, finish = np.asarray(edge.coords)[[0, -1], :2]
    unit = (finish - origin) / length
    faces = index.query(edge, "intersects")
    triangles = index.geometries[faces]
    pieces = shapely.intersection(triangles[shapely.area(triangles) > TOLERANCE_M**2], edge)
    contacts = shapely.get_coordinates(pieces)
    if not _covers_segment(pieces, origin, unit, length):
        triangles = index.geometries[index.query(edge, "dwithin", TOLERANCE_M)]
        triangles = triangles[shapely.area(triangles) > TOLERANCE_M**2]
        nearby = shapely.intersection(
            shapely.buffer(triangles, TOLERANCE_M, quad_segs=1), edge
        )
        if not _covers_segment(nearby, origin, unit, length):
            return None
        points = shapely.get_coordinates(triangles)
        on_edge = shapely.dwithin(shapely.points(points), edge, TOLERANCE_M)
        contacts = np.r_[contacts, points[on_edge]]

    distance = (contacts - origin) @ unit
    interior = (distance > TOLERANCE_M) & (distance < length - TOLERANCE_M)
    knots = np.unique(np.r_[0, distance[interior].round(7), length])
    xy = origin + knots[:, None] * unit
    xy[-1] = finish
    sample, face = index.query(shapely.points(xy), "dwithin", TOLERANCE_M)
    valid = shapely.area(index.geometries[face]) > TOLERANCE_M**2
    sample, face = sample[valid], face[valid]
    z = face_height(mesh, face, xy[sample])
    low, high = np.full(len(xy), np.inf), np.full(len(xy), -np.inf)
    np.minimum.at(low, sample, z)
    np.maximum.at(high, sample, z)
    if not np.isfinite(high).all() or np.any(high - low > TOLERANCE_M):
        return None
    on_face = shapely.intersects_xy(index.geometries[face], *xy[sample].T)
    actual = np.full(len(xy), np.inf)
    np.minimum.at(actual, sample[on_face], z[on_face])
    return shapely.LineString(
        np.c_[xy, np.where(np.isfinite(actual), actual, (low + high) / 2)]
    )


def pavement_contact_profiles(mesh, index, seam):
    profiles = []
    for line in shapely.get_parts(seam):
        if line.geom_type != "LineString" or line.is_empty:
            return ()
        for start, end in pairwise(shapely.force_2d(line).coords):
            if start == end:
                continue
            edge = shapely.LineString((start, end))
            profile = pavement_edge_profile(mesh, index, edge)
            if profile is None:
                return ()
            profiles.append(profile)
    return tuple(profiles)


def profile_grade(profile):
    steps = np.diff(shapely.get_coordinates(profile, include_z=True), axis=0)
    return float(np.max(np.abs(steps[:, 2]) / np.linalg.norm(steps[:, :2], axis=1)))


def pavement_route_profile(mesh, index, course):
    parts = pavement_contact_profiles(mesh, index, course)
    if not parts:
        return None
    points = [shapely.get_coordinates(part, include_z=True) for part in parts]
    if any(abs(a[-1, 2] - b[0, 2]) > TOLERANCE_M for a, b in pairwise(points)):
        return None
    return shapely.LineString(np.concatenate([points[0], *(p[1:] for p in points[1:])]))


def pavement_seam_step(first, second, seam, *, indices=None):
    """Measure the maximum step at the union of both surfaces' seam breakpoints."""
    if indices is None:
        indices = surface_index(first), surface_index(second)
    first, second = (
        pavement_contact_profiles(mesh, index, seam)
        for mesh, index in zip((first, second), indices, strict=True)
    )
    if not first or not second:
        return None
    maximum = 0.0
    for a, b in zip(first, second, strict=True):
        xyz_a, xyz_b = np.asarray(a.coords), np.asarray(b.coords)
        ends = xyz_a[[0, -1], :2]
        direction = ends[1] - ends[0]
        direction /= np.linalg.norm(direction)
        distances = [(xyz[:, :2] - ends[0]) @ direction for xyz in (xyz_a, xyz_b)]
        stations = np.union1d(*distances)
        heights = [
            np.interp(stations, distance, xyz[:, 2])
            for distance, xyz in zip(distances, (xyz_a, xyz_b), strict=True)
        ]
        maximum = max(maximum, np.max(np.abs(heights[0] - heights[1])))
    return float(maximum)


def intersection_points(path, index):
    faces = index.query(path, "intersects")
    return shapely.get_coordinates(shapely.intersection(path, index.geometries[faces]))


def sample_weights(mesh, index, xy):
    points = shapely.points(xy)
    faces = index.nearest(points)
    if not shapely.dwithin(points, index.geometries[faces], TOLERANCE_M).all():
        return None
    vertices = mesh.triangles[faces]
    return vertices, triangle_weights(mesh.vertices[vertices, :2], xy)


def curvature_part(mesh, index, xy, selected, count):
    samples = sample_weights(mesh, index, xy[selected])
    if samples is None:
        return None
    nodes, weights = samples
    stations = np.flatnonzero(selected)
    weights *= np.array([1, -2, 1])[stations % 3, None] / APPROACH_SLOPE_SAMPLE_M**2
    return csc_matrix(
        (weights.ravel(), (np.repeat(stations // 3, 3), nodes.ravel())),
        shape=(count, len(mesh.vertices)),
    )


def join_tracks(course, edge, endpoint, width):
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


def join_samples(path, contact, *indices):
    step = APPROACH_SLOPE_SAMPLE_M
    cuts = np.concatenate(
        (
            shapely.get_coordinates(path),
            *(intersection_points(path, i) for i in indices),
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


def fixed_join_curvature(
    course, edge, endpoint, width, top, height, valid_track, *, index=None
):
    if index is None:
        index = surface_index(top)
    step = APPROACH_SLOPE_SAMPLE_M
    for path, contact in join_tracks(course, edge, endpoint, width):
        if not valid_track(substring(path, 0, contact)):
            continue
        xy, on_link, count = join_samples(path, contact, index)
        rows = curvature_part(top, index, xy, on_link, count)
        if rows is not None:
            fixed = np.zeros(len(xy))
            fixed[~on_link] = height(xy[~on_link])
            bias = np.diff(fixed.reshape(-1, 3), n=2, axis=1).ravel() / step**2
            yield rows, bias
