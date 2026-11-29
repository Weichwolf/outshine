"""Sand profiles selected by surveyed and mapped sediment footprints."""

import numpy as np
import shapely

from outshine.materials.aeolian_sand import SAND_PROFILES
from outshine.places.sources import decode_vector
from outshine.terrain.ground_surface import (
    margin_weights,
    partition_triangles,
    terrain_triangles,
)
from outshine.vegetation.stand_habitat import polygon_components

from .regional import tile_rect


def sand_deposit(atlas, source, receipts, visible):
    geographic = np.asarray(visible.bounds).reshape(2, 2) / source.metres
    geographic += (source.lon, source.lat)
    for profile, area in atlas.sand_deposits(shapely.box(*geographic.ravel())):
        footprint = shapely.transform(area, lambda xy: source.metric(*xy.T))
        if footprint.intersects(visible):
            return SAND_PROFILES[profile], footprint

    for profile, footprint in mapped_deposits(source, receipts, atlas.sand_tiles):
        if footprint.intersects(visible):
            return SAND_PROFILES[profile], footprint
    return None, None


def mapped_deposits(source, receipts, tile_profiles):
    grouped = {}
    seen = set()
    for receipt in receipts:
        tile = tuple(receipt["tile"])
        profiles = tile_profiles.get(tile)
        if not profiles or receipt["kind"] != "vector" or receipt.get("missing"):
            continue
        if tile in seen:
            continue
        seen.add(tile)
        cover = decode_vector(receipt, layers=("landcover",)).get("landcover", {})
        nw, se = tile_rect(source, tile)
        bounds = shapely.box(nw[0], se[1], se[0], nw[1])
        for feature in cover.get("features", ()):
            profile = profiles.get(feature.get("id"))
            if profile is None or feature["properties"].get("class") != "sand":
                continue
            layer = {"landcover": cover | {"features": [feature]}}
            for _, geometry, _ in source.metric_features(
                receipt, ("landcover",), layer
            ):
                clipped = shapely.make_valid(geometry).intersection(bounds)
                grouped.setdefault(profile, []).extend(polygon_components(clipped))
    for profile, areas in sorted(grouped.items()):
        yield profile, shapely.union_all(areas, grid_size=1e-6)


def regional_sand(name, vertices, faces, footprint, material, inner_edge=None):
    if footprint is None or name not in ("regional soil", "sand") or not len(faces):
        yield name, vertices, faces
        return
    xyz, indices = np.asarray(vertices), np.asarray(faces)
    xy = xyz[indices, :2]
    low, high = np.asarray(footprint.bounds).reshape(2, 2)
    nearby = ((xy.max(axis=1) >= low) & (xy.min(axis=1) <= high)).all(axis=1)
    if (~nearby).any():
        yield name, vertices, indices[~nearby]
    if nearby.any():
        triangles = indices[nearby]
        points = xy[nearby]
        window = shapely.box(*np.r_[points.min(axis=(0, 1)), points.max(axis=(0, 1))])
        clipped = footprint.intersection(window)
        areas = polygon_components(clipped)
        if not areas:
            yield name, vertices, triangles
            return
        if triangles.shape[1] == 4:
            triangles = terrain_triangles(triangles)
        yield from partition_triangles(
            xyz,
            triangles,
            np.zeros(len(triangles), dtype=int),
            (name, material),
            {1: shapely.union_all(areas)},
            breaks=() if inner_edge is None else (inner_edge.intersection(window),),
        )


def sand_margin(edge, vertices, width):
    points = np.asarray(vertices)[:, :2]
    if not len(points):
        return None
    window = shapely.box(*np.r_[points.min(axis=0) - width, points.max(axis=0) + width])
    nearby = edge.intersection(window)
    return None if nearby.is_empty else margin_weights(nearby, points, width)
