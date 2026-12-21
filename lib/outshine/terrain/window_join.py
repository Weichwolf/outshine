"""Share final mesh stations across fitted terrain boundaries."""

import numpy as np

from outshine.geometry.triangulation import TRIANGLE_EDGES, split_boundary_edges
from outshine.terrain.ground_surface import terrain_triangles

STATION_TOLERANCE_M = 2e-6
HEIGHT_TOLERANCE_M = 1e-4


def _boundary_batches(vertices, faces, boundaries):
    """Keep point contacts as well as complete rim edges in side and slot order."""
    edges, candidates = [], []
    xy = vertices[:, :2]
    for axis, side, low, high, reference_sign in boundaries:
        distance = xy[:, axis] - side
        along = xy[:, 1 - axis]
        on_side = abs(distance) <= STATION_TOLERANCE_M
        points = np.flatnonzero(on_side)
        if not len(points):
            continue
        offsets = along[points]
        inside = (offsets >= low - STATION_TOLERANCE_M) & (offsets <= high + STATION_TOLERANCE_M)
        on_side[points] = inside
        points = points[inside]
        if not len(points):
            continue
        candidates.append(points)
        if len(points) < 2:
            continue
        corners = on_side[faces]
        for slot, (a, b) in enumerate(TRIANGLE_EDGES):
            first, last, opposite = faces[:, a], faces[:, b], faces[:, (slot + 2) % 3]
            rows = np.flatnonzero(corners[:, a] & corners[:, b])
            if not len(rows):
                continue
            on_edge = abs(along[first[rows]] - along[last[rows]]) > STATION_TOLERANCE_M
            on_edge &= abs(distance[opposite[rows]]) > STATION_TOLERANCE_M
            rows = rows[on_edge]
            if len(rows):
                reference = distance[opposite[rows]] * reference_sign > 0
                edges.append(((axis, side, low, high), reference, rows, slot, first[rows], last[rows]))
    return edges, candidates


def sorted_stations(points, along):
    points = points.reshape(-1, 3)
    # Preserve coordinate order for stacked stations at the same distance.
    order = np.lexsort((points[:, 2], points[:, 1 - along], points[:, along]))
    rows = points[order]
    keep = np.ones(len(rows), dtype=bool)
    keep[1:] = np.any(rows[1:] != rows[:-1], axis=1)
    return rows[keep]


def snap_stations(points, reference, along):
    """Prefer an existing reference station when positions agree within fit tolerance."""
    result = np.array(points, dtype=np.result_type(points, reference), copy=True)
    stations = reference[:, along]
    lo = np.searchsorted(stations, points[:, along] - STATION_TOLERANCE_M)
    hi = np.searchsorted(stations, points[:, along] + STATION_TOLERANCE_M, side="right")
    # Only stacked or nearly coincident stations need the tie breaker.
    single = np.flatnonzero(hi == lo + 1)
    matches = reference[lo[single]]
    compatible = abs(matches[:, 2] - points[single, 2]) <= HEIGHT_TOLERANCE_M
    result[single[compatible]] = matches[compatible]
    for row in np.flatnonzero(hi > lo + 1):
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


def align_draw_vertices(vertices, candidates, borders, stations, fitted_rims):
    # Every point that can move starts on at least one rim. Recheck this
    # union after each side so a snapped corner can join a second rim.
    rows = candidates[0] if len(candidates) == 1 else np.unique(np.concatenate(candidates))
    result = vertices[rows]
    changed = False
    for side in borders:
        axis, border, low, high = side
        along = 1 - axis
        # The same corner can appear in a partition that touches the rim only
        # at a point. Use one position for every compatible copy.
        mask = (abs(result[:, axis] - border) <= STATION_TOLERANCE_M) & (
            (result[:, along] >= low - STATION_TOLERANCE_M)
            & (result[:, along] <= high + STATION_TOLERANCE_M)
        )
        points = result[mask]
        if not len(points):
            continue
        fitted = fit_stations(points, fitted_rims[side], along) if side in fitted_rims else points
        aligned = snap_stations(fitted, stations[side][0], along)
        if not np.array_equal(points, aligned):
            changed = True
            if result.dtype != np.float64:
                result = result.astype(float)
            result[mask] = aligned
    if not changed:
        return vertices
    aligned = np.array(vertices, dtype=float, copy=True)
    aligned[rows] = result
    return aligned


def split_candidates(vertices, edges, stations):
    """Search a whole side together, then emit in the original triangle order."""
    groups = {}
    for index, (side, preferred, _, _, first, last) in enumerate(edges):
        groups.setdefault((side, preferred), []).append((index, first, last))
    candidates = []
    for (side, preferred), group in groups.items():
        along = 1 - side[0]
        opposite = stations[side][int(preferred)]
        indices, first, last = np.asarray(group).T
        start, end = vertices[first, along], vertices[last, along]
        low, high = np.minimum(start, end), np.maximum(start, end)
        lo = np.searchsorted(opposite[:, along], low + STATION_TOLERANCE_M, side="right")
        hi = np.searchsorted(opposite[:, along], high - STATION_TOLERANCE_M)
        for i in np.flatnonzero(hi > lo):
            candidates.append((indices[i], opposite[lo[i]:hi[i]]))
    for index, points in sorted(candidates):
        yield edges[index], points


def split_draw(draw, faces, edges, borders, stations, fitted_rims, candidates):
    splits = {}
    original = np.asarray(draw.vertices)
    fitted_sides = {
        side: fitted_rims[side]
        for side, reference, *_ in edges if not reference and side in fitted_rims
    }
    vertices = align_draw_vertices(original, candidates, borders, stations, fitted_sides)
    for edge, points in split_candidates(vertices, edges, stations):
        side, reference_side, row, slot, first, last = edge
        along = 1 - side[0]
        fit = not reference_side and side in fitted_sides
        start, end = vertices[first, along], vertices[last, along]
        if len(points) == 1 and draw.blend is None and draw.normals is None:
            # Most plain terrain edges need just one additional station.
            fraction = (points[0, along] - start) / (end - start)
            height = vertices[first, 2] + fraction * (vertices[last, 2] - vertices[first, 2])
            if fit or abs(points[0, 2] - height) <= HEIGHT_TOLERANCE_M:
                splits.setdefault(row, {})[slot] = points
            continue
        fraction = (points[:, along] - start) / (end - start)
        height = vertices[first, 2] + fraction * (vertices[last, 2] - vertices[first, 2])
        if not fit:
            compatible = abs(points[:, 2] - height) <= HEIGHT_TOLERANCE_M
            points, fraction = points[compatible], fraction[compatible]
        if not len(points):
            continue
        # Several partitions can carry the same station with small roundoff.
        if len(points) > 1:
            distinct = np.empty(len(points), dtype=bool)
            distinct[0] = True
            distinct[1:] = np.diff(points[:, along]) > STATION_TOLERANCE_M
            points, fraction = points[distinct], fraction[distinct]
        fields = [points]
        for field in (draw.blend, draw.normals):
            if field is not None:
                a, b = np.asarray(field[[first, last]]).reshape(2, -1)
                fields.append(a + fraction[:, None] * (b - a))
        samples = points if len(fields) == 1 else np.column_stack(fields)
        splits.setdefault(row, {})[slot] = samples if start < end else samples[::-1]
    if not splits:
        return draw if vertices is original else draw._replace(vertices=vertices)

    fields = [field for field in (vertices, draw.blend, draw.normals) if field is not None]
    samples = vertices if len(fields) == 1 else np.column_stack(fields)
    samples, faces = split_boundary_edges(samples, faces, splits)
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
        edges, candidates = _boundary_batches(vertices, faces, borders)
        if not candidates:
            continue
        meshes[index] = faces, edges, sorted({border[:4] for border in borders}), candidates
        for side, reference, _, _, first, last in edges:
            pair = groups.setdefault(side, ([], []))
            endpoints = vertices[np.column_stack((first, last))]
            if reference.any():
                pair[0].append(endpoints[reference])
            if not reference.all():
                pair[1].append(endpoints[~reference])
    stations, fitted_rims = {}, {}
    for side, (preferred, adjacent) in groups.items():
        if preferred and adjacent:
            axis = side[0]
            along = 1 - axis
            segments = np.concatenate(preferred)
            reference = sorted_stations(segments, along)
            neighbor = sorted_stations(np.concatenate(adjacent), along)
            if fit_adjacent:
                segments = np.take_along_axis(
                    segments, np.argsort(segments[:, :, along], axis=1)[:, :, None], axis=1,
                )
                fitted_rims[side] = segments[np.argsort(segments[:, 0, along], kind="stable")]
                neighbor = fit_stations(neighbor, fitted_rims[side], along)
            neighbor = snap_stations(neighbor, reference, along)
            stations[side] = reference, sorted_stations(neighbor, along)
    for index, draw in enumerate(draws):
        if index in meshes:
            faces, batches, borders, candidates = meshes[index]
            shared = [side for side in borders if side in stations]
            if shared:
                edges = [
                    (side, preferred, row, slot, a, b)
                    for side, reference, rows, slot, first, last in batches if side in stations
                    for preferred, row, a, b in zip(reference, rows, first, last, strict=True)
                ]
                draw = split_draw(draw, faces, edges, shared, stations, fitted_rims, candidates)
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
