"""Share final mesh stations where fitted terrain crosses the local window."""

import numpy as np

from outshine.geometry.triangulation import TRIANGLE_EDGES, split_boundary_edges
from outshine.terrain.ground_surface import terrain_triangles

STATION_TOLERANCE_M = 2e-6
HEIGHT_TOLERANCE_M = 1e-4


def window_edges(vertices, faces, radius):
    xy = vertices[:, :2]
    for axis in (0, 1):
        for side in (-radius, radius):
            distance = xy[:, axis] - side
            on_side = (abs(distance) <= STATION_TOLERANCE_M) & (
                abs(xy[:, 1 - axis]) <= radius + STATION_TOLERANCE_M
            )
            if on_side.sum() < 2:
                continue
            for slot, (a, b) in enumerate(TRIANGLE_EDGES):
                first, last, opposite = faces[:, [a, b, (slot + 2) % 3]].T
                along = xy[:, 1 - axis]
                on_edge = on_side[first] & on_side[last]
                on_edge &= abs(along[first] - along[last]) > STATION_TOLERANCE_M
                on_edge &= abs(distance[opposite]) > STATION_TOLERANCE_M
                for row in np.flatnonzero(on_edge):
                    inside = distance[opposite[row]] * side < 0
                    yield (axis, side), bool(inside), row, slot, first[row], last[row]


def sorted_stations(points, along):
    unique = np.unique(points.reshape(-1, 3), axis=0)
    return unique[np.argsort(unique[:, along], kind="stable")]


def snap_stations(points, local, along):
    """Prefer an existing local station when positions agree within fit tolerance."""
    result = np.array(points, dtype=np.result_type(points, local), copy=True)
    stations = local[:, along]
    lo = np.searchsorted(stations, points[:, along] - STATION_TOLERANCE_M)
    hi = np.searchsorted(stations, points[:, along] + STATION_TOLERANCE_M, side="right")
    for row in np.flatnonzero(hi > lo):
        nearby = local[lo[row]:hi[row]]
        compatible = abs(nearby[:, 2] - points[row, 2]) <= HEIGHT_TOLERANCE_M
        choices = nearby[compatible]
        if len(choices):
            nearest = np.lexsort((
                abs(choices[:, 2] - points[row, 2]),
                abs(choices[:, along] - points[row, along]),
            ))[0]
            result[row] = choices[nearest]
    return result


def split_draw(draw, faces, edges, stations):
    snapped = {}
    splits = {}
    vertices = np.asarray(draw.vertices)
    for side, inside, row, slot, first, last in edges:
        axis, _ = side
        along = 1 - axis
        local, regional = stations[side]
        endpoints = vertices[[first, last]]
        if not inside and len(local):
            endpoints = snap_stations(endpoints, local, along)
            for index, point in zip((first, last), endpoints, strict=True):
                if not np.array_equal(point, vertices[index]):
                    snapped[index] = point
        opposite = regional if inside else local
        start, end = endpoints[:, along]
        low, high = sorted((start, end))
        if high - low <= STATION_TOLERANCE_M:
            continue
        lo = np.searchsorted(opposite[:, along], low + STATION_TOLERANCE_M, side="right")
        hi = np.searchsorted(opposite[:, along], high - STATION_TOLERANCE_M)
        points = opposite[lo:hi]
        fraction = (points[:, along] - start) / (end - start)
        height = endpoints[0, 2] + fraction * (endpoints[1, 2] - endpoints[0, 2])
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
    if not snapped and not splits:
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


def join_ground_window(draws, materials, radius):
    """Retriangulate final ground rims on their union of coincident stations."""
    meshes, groups = {}, {}
    draws = list(draws)
    for index, draw in enumerate(draws):
        if draw.material not in materials or not len(draw.faces):
            continue
        vertices = np.asarray(draw.vertices)
        faces = np.asarray(draw.faces, dtype=int)
        if faces.shape[1] == 4:
            faces = terrain_triangles(faces)
        edges = list(window_edges(vertices, faces, radius))
        if edges:
            meshes[index] = faces, edges
        for side, inside, _, _, first, last in edges:
            groups.setdefault(side, ([], []))[int(not inside)].append(vertices[[first, last]])
    stations = {}
    for side, (interior, exterior) in groups.items():
        if interior and exterior:
            axis, _ = side
            along = 1 - axis
            local = sorted_stations(np.asarray(interior), along)
            regional = sorted_stations(np.asarray(exterior), along)
            regional = snap_stations(regional, local, along)
            stations[side] = local, sorted_stations(regional, along)
    for index, draw in enumerate(draws):
        if index in meshes:
            faces, edges = meshes[index]
            draw = split_draw(draw, faces, (edge for edge in edges if edge[0] in stations), stations)
        yield draw
