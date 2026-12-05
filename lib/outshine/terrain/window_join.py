"""Share final mesh stations across fitted terrain boundaries."""

import numpy as np

from outshine.geometry.triangulation import TRIANGLE_EDGES, split_boundary_edges
from outshine.terrain.ground_surface import terrain_triangles

STATION_TOLERANCE_M = 2e-6
HEIGHT_TOLERANCE_M = 1e-4


def boundary_edges(vertices, faces, boundaries):
    xy = vertices[:, :2]
    for axis, side, low, high, reference_sign in boundaries:
        distance = xy[:, axis] - side
        along = xy[:, 1 - axis]
        on_side = (abs(distance) <= STATION_TOLERANCE_M) & (
            (along >= low - STATION_TOLERANCE_M) & (along <= high + STATION_TOLERANCE_M)
        )
        if on_side.sum() < 2:
            continue
        for slot, (a, b) in enumerate(TRIANGLE_EDGES):
            first, last, opposite = faces[:, [a, b, (slot + 2) % 3]].T
            on_edge = on_side[first] & on_side[last]
            on_edge &= abs(along[first] - along[last]) > STATION_TOLERANCE_M
            on_edge &= abs(distance[opposite]) > STATION_TOLERANCE_M
            for row in np.flatnonzero(on_edge):
                reference = distance[opposite[row]] * reference_sign > 0
                yield (axis, side, low, high), bool(reference), row, slot, first[row], last[row]


def sorted_stations(points, along):
    unique = np.unique(points.reshape(-1, 3), axis=0)
    return unique[np.argsort(unique[:, along], kind="stable")]


def snap_stations(points, reference, along):
    """Prefer an existing reference station when positions agree within fit tolerance."""
    result = np.array(points, dtype=np.result_type(points, reference), copy=True)
    stations = reference[:, along]
    lo = np.searchsorted(stations, points[:, along] - STATION_TOLERANCE_M)
    hi = np.searchsorted(stations, points[:, along] + STATION_TOLERANCE_M, side="right")
    for row in np.flatnonzero(hi > lo):
        nearby = reference[lo[row]:hi[row]]
        compatible = abs(nearby[:, 2] - points[row, 2]) <= HEIGHT_TOLERANCE_M
        choices = nearby[compatible]
        if len(choices):
            nearest = np.lexsort((
                abs(choices[:, 2] - points[row, 2]),
                abs(choices[:, along] - points[row, along]),
            ))[0]
            result[row] = choices[nearest]
    return result


def fit_stations(points, segments, along):
    """Match the coarse horizon samples to the planes of the fitted rim."""
    start, end = segments.transpose(1, 0, 2)
    index = np.searchsorted(start[:, along], points[:, along] + STATION_TOLERANCE_M) - 1
    rows = (index >= 0) & (points[:, along] <= end[index, along] + STATION_TOLERANCE_M)
    a, b = start[index[rows]], end[index[rows]]
    fraction = (points[rows, along] - a[:, along]) / (b[:, along] - a[:, along])
    result = np.array(points, dtype=float, copy=True)
    result[rows] = a + fraction.clip(0, 1)[:, None] * (b - a)
    return result


def fit_draw_vertices(vertices, edges, stations, fitted_rims):
    sides = {side for side, reference, *_ in edges if not reference and side in fitted_rims}
    if not sides:
        return vertices
    result = np.array(vertices, dtype=float, copy=True)
    for side in sorted(sides):
        axis, border, low, high = side
        along = 1 - axis
        # Clipped horizon triangles can have duplicate corners. Move every
        # copy, including those in triangles that only touch the rim at a point.
        mask = (abs(result[:, axis] - border) <= STATION_TOLERANCE_M) & (
            (result[:, along] >= low - STATION_TOLERANCE_M)
            & (result[:, along] <= high + STATION_TOLERANCE_M)
        )
        points = fit_stations(result[mask], fitted_rims[side], along)
        result[mask] = snap_stations(points, stations[side][0], along)
    return result


def split_draw(draw, faces, edges, stations, fitted_rims):
    snapped = {}
    splits = {}
    original = np.asarray(draw.vertices)
    vertices = fit_draw_vertices(original, edges, stations, fitted_rims)
    for side, reference_side, row, slot, first, last in edges:
        axis = side[0]
        along = 1 - axis
        reference, neighbor = stations[side]
        endpoints = vertices[[first, last]]
        fit = not reference_side and side in fitted_rims
        if not reference_side and not fit:
            endpoints = snap_stations(endpoints, reference, along)
            for index, point in zip((first, last), endpoints, strict=True):
                if not np.array_equal(point, vertices[index]):
                    snapped[index] = point
        opposite = neighbor if reference_side else reference
        start, end = endpoints[:, along]
        low, high = sorted((start, end))
        if high - low <= STATION_TOLERANCE_M:
            continue
        lo = np.searchsorted(opposite[:, along], low + STATION_TOLERANCE_M, side="right")
        hi = np.searchsorted(opposite[:, along], high - STATION_TOLERANCE_M)
        points = opposite[lo:hi]
        fraction = (points[:, along] - start) / (end - start)
        height = endpoints[0, 2] + fraction * (endpoints[1, 2] - endpoints[0, 2])
        if not fit:
            compatible = abs(points[:, 2] - height) <= HEIGHT_TOLERANCE_M
            points, fraction = points[compatible], fraction[compatible]
        if not len(points):
            continue
        # Several partitions can carry the same station with small roundoff.
        distinct = np.r_[True, np.diff(points[:, along]) > STATION_TOLERANCE_M]
        points, fraction = points[distinct], fraction[distinct]
        fields = [points]
        for field in (draw.blend, draw.normals):
            if field is not None:
                a, b = np.asarray(field[[first, last]]).reshape(2, -1)
                fields.append(a + fraction[:, None] * (b - a))
        samples = np.column_stack(fields)
        splits.setdefault(row, {})[slot] = samples if start < end else samples[::-1]
    if vertices is original and not snapped and not splits:
        return draw
    vertices = np.array(vertices, dtype=float, copy=True)
    for index, point in snapped.items():
        vertices[index] = point
    if not splits:
        return draw._replace(vertices=vertices)

    fields = (field for field in (vertices, draw.blend, draw.normals) if field is not None)
    samples, faces = split_boundary_edges(np.column_stack(tuple(fields)), faces, splits)
    blend = draw.blend
    if blend is not None:
        shape = blend.shape[1:]
        blend = samples[:, 3:3 + np.prod(shape, dtype=int)].reshape(len(samples), *shape)
    normals = None if draw.normals is None else samples[:, -3:]
    return draw._replace(vertices=samples[:, :3], faces=faces, blend=blend, normals=normals)


def join_ground_boundaries(draws, boundaries, *, fit_adjacent=False):
    """Retriangulate fitted rims on their union of coincident stations."""
    meshes, groups = {}, {}
    for index, (draw, borders) in enumerate(zip(draws, boundaries, strict=True)):
        if not borders or not len(draw.faces):
            continue
        vertices = np.asarray(draw.vertices)
        faces = np.asarray(draw.faces, dtype=int)
        if faces.shape[1] == 4:
            faces = terrain_triangles(faces)
        edges = list(boundary_edges(vertices, faces, borders))
        if edges:
            meshes[index] = faces, edges
        for side, reference_side, _, _, first, last in edges:
            groups.setdefault(side, ([], []))[int(not reference_side)].append(vertices[[first, last]])
    stations, fitted_rims = {}, {}
    for side, (preferred, adjacent) in groups.items():
        if preferred and adjacent:
            axis = side[0]
            along = 1 - axis
            reference = sorted_stations(np.asarray(preferred), along)
            neighbor = sorted_stations(np.asarray(adjacent), along)
            if fit_adjacent:
                segments = np.asarray(preferred)
                segments = np.take_along_axis(
                    segments, np.argsort(segments[:, :, along], axis=1)[:, :, None], axis=1,
                )
                fitted_rims[side] = segments[np.argsort(segments[:, 0, along], kind="stable")]
                neighbor = fit_stations(neighbor, fitted_rims[side], along)
            neighbor = snap_stations(neighbor, reference, along)
            stations[side] = reference, sorted_stations(neighbor, along)
    for index, draw in enumerate(draws):
        if index in meshes:
            faces, edges = meshes[index]
            draw = split_draw(
                draw, faces, [edge for edge in edges if edge[0] in stations], stations, fitted_rims,
            )
        yield draw


def join_ground_window(draws, materials, radius):
    draws = list(draws)
    borders = [
        (axis, side, -radius, radius, sign)
        for axis in (0, 1) for side, sign in ((-radius, 1), (radius, -1))
    ]
    return join_ground_boundaries(
        draws, (borders if draw.material in materials else () for draw in draws),
    )
