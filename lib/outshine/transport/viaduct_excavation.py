"""Expose prescribed bridge floors where they enter the bank."""

from itertools import pairwise

import numpy as np
import shapely


def _above_floor(triangle, levels):
    result = []
    for i, j in ((2, 0), (0, 1), (1, 2)):
        a, b = levels[[i, j]]
        if (a > 0) != (b > 0):
            t = a / (a - b)
            result.append(triangle[i] + t * (triangle[j] - triangle[i]))
        if b > 0:
            result.append(triangle[j])
    return shapely.Polygon(result) if len(result) >= 3 else shapely.Polygon()


def viaduct_excavation(deck, vertices, faces, extent, water):
    land = deck.footprint.intersection(extent).difference(water)
    if land.is_empty:
        return shapely.Polygon()
    z = vertices[:, 2] - deck.height(vertices[:, :2])
    triangles = faces[np.any(z[faces] > 0, axis=1)]
    xy = vertices[triangles, :2]
    west, south, east, north = land.bounds
    nearby = np.all(xy.max(axis=1) >= [west, south], axis=1) & np.all(
        xy.min(axis=1) <= [east, north], axis=1
    )
    xy, levels = xy[nearby], z[triangles[nearby]]
    buried = (levels > 0).all(axis=1)
    above = shapely.union_all(
        [
            *shapely.polygons(xy[buried]),
            *(
                _above_floor(triangle, values)
                for triangle, values in zip(xy[~buried], levels[~buried], strict=True)
            ),
        ],
        grid_size=1e-7,
    )
    return land.intersection(above, grid_size=1e-7)


def excavation_wall_edges(deck, cut, extent):
    side = deck.footprint.boundary.intersection(cut.buffer(3e-7)).difference(
        extent.boundary
    )
    for line in shapely.get_parts(shapely.segmentize(side, 2.0)):
        if line.geom_type != "LineString":
            continue
        for a, b in pairwise(np.asarray(line.coords)):
            travel = b - a
            if abs(travel @ deck.direction) > 0.35 * np.linalg.norm(travel):
                yield (a, b)
