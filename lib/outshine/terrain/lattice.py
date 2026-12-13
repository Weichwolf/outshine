"""Triangulated rectangular terrain, increasing east and north."""

import numpy as np
import shapely


def lattice(x, y, z):
    east, north = np.meshgrid(x, y)
    xy = np.column_stack((east.ravel(), north.ravel()))
    elevation = z(xy) if callable(z) else np.asarray(z).ravel()
    first = np.arange(len(xy)).reshape(len(y), len(x))[:-1, :-1].ravel()
    return np.column_stack((xy, elevation)), first[:, None] + [0, 1, len(x) + 1, len(x)]


def terrain_grid(source, radius):
    axis = np.linspace(-radius, radius, 65)
    return lattice(axis, axis, source.height)


def axes(vertices):
    size = np.searchsorted(vertices[:, 1], vertices[0, 1], side="right")
    return vertices[:size, 0], vertices[::size, 1]


def _cell(east, north, points):
    x, y = np.asarray(points).T
    i = np.clip(np.searchsorted(east, x, side="right") - 1, 0, len(east) - 2)
    j = np.clip(np.searchsorted(north, y, side="right") - 1, 0, len(north) - 2)
    u = (x - east[i]) / (east[i + 1] - east[i])
    v = (y - north[j]) / (north[j + 1] - north[j])
    return i + j * len(east), u, v


def _height(u, v, corners):
    a, b, c, d = corners.T
    return a + np.where(u >= v, u * (b - a) + v * (c - b), v * (d - a) + u * (c - d))


def terrain_stencil(vertices, points):
    """Vertices and linear weights on the same diagonal as terrain_height."""
    east, north = axes(vertices)
    first, u, v = _cell(east, north, points)
    ids = first[:, None] + [0, 1, len(east) + 1, len(east)]
    weights = np.column_stack(
        (
            1 - np.maximum(u, v),
            np.maximum(u - v, 0),
            np.minimum(u, v),
            np.maximum(v - u, 0),
        )
    )
    return ids, weights


def terrain_height(vertices, points):
    return lattice_height(*axes(vertices), vertices[:, 2], points)


def lattice_height(east, north, heights, points):
    first, u, v = _cell(east, north, points)
    return _height(u, v, heights[first[:, None] + [0, 1, len(east) + 1, len(east)]])


def corridor_lattice(east, north, corridor, elevation):
    bands = shapely.box(east[0], north[:-1], east[-1], north[1:])
    pieces, row = shapely.get_parts(
        shapely.intersection(bands, corridor), return_index=True
    )
    used = ~shapely.is_empty(pieces)
    left, _, right, _ = shapely.bounds(pieces[used]).T
    first = np.maximum(0, np.searchsorted(east, left, side="left") - 1)
    last = np.minimum(len(east) - 1, np.searchsorted(east, right, side="right"))
    count = last - first
    bases = row[used] * len(east) + first
    starts = np.cumsum(count) - count
    cells = np.unique(np.repeat(bases - starts, count) + np.arange(count.sum()))
    corners = cells[:, None] + [0, 1, len(east) + 1, len(east)]
    ids, faces = np.unique(corners, return_inverse=True)
    faces = faces.reshape(-1, 4)
    y, x = np.divmod(ids, len(east))
    xy = np.c_[east[x], north[y]]
    z = elevation(xy)

    def sample(points):
        cell, u, v = _cell(east, north, points)
        index = np.searchsorted(cells, cell)
        used = (index < len(cells)) & (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
        used[used] &= cells[index[used]] == cell[used]
        result = np.full(len(cell), np.nan)
        result[used] = _height(u[used], v[used], z[faces[index[used]]])
        return result

    return np.c_[xy, z], faces, sample


def boundary_stations(vertices, radius):
    east, north = axes(vertices)
    xx, yy = [east, [-radius, radius]], [north, [-radius, radius]]
    for edge in (-radius, radius):
        for cells, cross, result in ((east, north, yy), (north, east, xx)):
            i = np.searchsorted(cells, edge, side="right") - 1
            if 0 <= i < len(cells) - 1:
                fraction = (edge - cells[i]) / (cells[i + 1] - cells[i])
                result.append(cross[:-1] + fraction * np.diff(cross))
    return np.unique(np.concatenate(xx)), np.unique(np.concatenate(yy))


def overlap_indices(wider, local):
    east, north = axes(wider)
    x, y = axes(local)
    column = np.searchsorted(east, x)
    row = np.searchsorted(north, y)
    if (
        column[-1] >= len(east)
        or row[-1] >= len(north)
        or not np.array_equal(east[column], x)
        or not np.array_equal(north[row], y)
    ):
        return None
    return (row[:, None] * len(east) + column).ravel()


def _context_axis(samples, minimum, maximum, outer_step):
    first = max(0, np.searchsorted(samples, minimum, side="right") - 1)
    last = min(len(samples) - 1, np.searchsorted(samples, maximum))
    step = min(outer_step, np.median(np.diff(samples)))
    before = max(0, int(np.ceil((samples[first] - minimum) / step)))
    after = max(0, int(np.ceil((maximum - samples[last]) / step)))
    return np.r_[
        samples[first] - step * np.arange(before, 0, -1),
        samples[first : last + 1],
        samples[last] + step * np.arange(1, after + 1),
    ]


def context_terrain(corridor, vertices, outside_height, outer_step):
    west, south, east, north = corridor.bounds
    local_x, local_y = axes(vertices)
    local = shapely.box(local_x[0], local_y[0], local_x[-1], local_y[-1])

    def heights(points):
        inside = shapely.intersects_xy(local, *points.T)
        z = np.empty(len(points))
        z[inside] = terrain_height(vertices, points[inside])
        if not inside.all():
            z[~inside] = outside_height(points[~inside])
        return z

    return corridor_lattice(
        _context_axis(local_x, west, east, outer_step),
        _context_axis(local_y, south, north, outer_step),
        corridor,
        heights,
    )
