"""Expose prescribed bridge floors where they enter the bank."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import face_height, triangle_weights


def _above_floor(polygon, levels):
    result = []
    for j in range(len(polygon)):
        i = j - 1
        a, b = levels[i], levels[j]
        if (a > 0) != (b > 0):
            t = a / (a - b)
            result.append(polygon[i] + t * (polygon[j] - polygon[i]))
        if b > 0:
            result.append(polygon[j])
    return shapely.Polygon(result) if len(result) >= 3 else shapely.Polygon()


def pavement_excavation(pavement, vertices, faces, area, *, contact_margin_m=0.0):
    area = polygonal_area(area)
    if area.is_empty:
        return area
    road = shapely.polygons(pavement.vertices[pavement.triangles, :2])
    xy = vertices[faces, :2]
    west, south, east, north = area.bounds
    near = np.flatnonzero(
        np.all(xy.max(axis=1) >= [west, south], axis=1)
        & np.all(xy.min(axis=1) <= [east, north], axis=1)
    )
    soil = shapely.polygons(xy[near])
    below, above = shapely.STRtree(road).query(soil, "intersects")
    panels = shapely.intersection(soil[below], road[above])
    valid = shapely.area(panels) > 1e-9
    points, owner = shapely.get_coordinates(
        shapely.get_exterior_ring(panels[valid]), return_index=True
    )
    ground = vertices[faces[near[below[valid][owner]]]]
    elevation = (triangle_weights(ground[:, :, :2], points) * ground[:, :, 2]).sum(
        axis=1
    )
    gaps = (
        elevation
        - face_height(pavement, above[valid][owner], points)
        + contact_margin_m
    )
    stops = np.flatnonzero(np.diff(owner)) + 1
    patches = [
        _above_floor(outline[:-1], dz[:-1])
        for outline, dz in zip(
            np.split(points, stops), np.split(gaps, stops), strict=True
        )
        if (dz > 1e-7).any()
    ]
    cut = polygonal_area(shapely.union_all(patches, grid_size=1e-7))
    return polygonal_area(area.intersection(cut, grid_size=1e-7))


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
