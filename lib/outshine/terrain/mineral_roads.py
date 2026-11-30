"""Apply documented mineral surfacing to the solved carriageway mesh."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.places.sources import decode_vector
from outshine.vegetation.plant_sites import patch_density

from .ground_surface import at_grade_width, partition_triangles, route_area

SALT_ROAD = "salt-bound aggregate road"
SAND_ACCESS = "compacted sand access"
MINERAL_ROAD_BLENDS = {SALT_ROAD: "sand", SAND_ACCESS: "sand"}
SHOULDER_BREAKS_M = (0.24, 0.63, 1.22)


def mapped_mineral_roads(source, tile_profiles):
    profiles = defaultdict(list)
    for receipt in source.receipts:
        matches = tile_profiles.get(tuple(receipt["tile"]))
        if not matches or receipt["kind"] != "vector" or receipt.get("missing"):
            continue
        layer = decode_vector(receipt, layers=("transportation",)).get("transportation")
        if not layer:
            continue
        features = [
            feature
            for feature in layer["features"]
            if feature.get("id") in matches
            and feature["properties"].get("surface") in (None, "paved")
            and feature["properties"].get("class") not in {"path", "track"}
        ]
        selected = {"transportation": layer | {"features": features}}
        for feature, (_, geometry, tags) in zip(
            features,
            source.metric_features(receipt, ("transportation",), selected),
            strict=True,
        ):
            width = at_grade_width(tags)
            if width is not None:
                profiles[matches[feature["id"]]].append(route_area(geometry, width))
    return {name: shapely.union_all(areas) for name, areas in profiles.items()}


def sand_shoulder_weights(source, vertices, edge, seed):
    xy = np.asarray(vertices)[:, :2]
    distance = shapely.distance(shapely.points(xy), edge)
    drift = patch_density(source, xy, seed, scale=0.21)
    width = 0.38 + 0.84 * drift
    cover = np.clip(1 - distance / width, 0, 1)
    return (0.97 * cover).astype("f4")


def mineral_road_draws(source, vertices, faces, road, sand, profiles, seed):
    if road is None or road.is_empty:
        yield "road", vertices, faces, None
        return
    names = ("road", *profiles)
    xyz, triangles = np.asarray(vertices), np.asarray(faces, dtype=int)
    bounds = shapely.box(*road.bounds)
    footprints = {
        label: area.intersection(bounds)
        for label, area in enumerate(profiles.values(), 1)
        if area.intersects(bounds)
    }
    if not footprints:
        yield "road", vertices, faces, None
        return
    sand_edge = (
        road.boundary.intersection(sand)
        if sand is not None
        else shapely.MultiLineString()
    )
    borders = {
        names[label]: sand_edge.intersection(area.buffer(0.01))
        for label, area in footprints.items()
    }
    if SALT_ROAD in borders and SAND_ACCESS in profiles:
        salt = footprints[names.index(SALT_ROAD)]
        sand_access = profiles[SAND_ACCESS].buffer(0.01)
        borders[SALT_ROAD] = borders[SALT_ROAD].union(
            salt.boundary.intersection(sand_access)
        )
    breaks = [
        edge.buffer(distance, quad_segs=3).boundary.intersection(road)
        for edge in borders.values()
        if not edge.is_empty
        for distance in SHOULDER_BREAKS_M
    ]
    for name, points, indices in partition_triangles(
        xyz,
        triangles,
        np.zeros(len(triangles), dtype=int),
        names,
        footprints,
        breaks=breaks,
    ):
        edge = borders.get(name)
        weights = None
        if edge is not None:
            weights = (
                np.zeros(len(points), dtype="f4")
                if edge.is_empty
                else sand_shoulder_weights(source, points, edge, seed)
            )
        yield name, points, indices, weights
