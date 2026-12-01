"""Apply documented mineral surfacing to the solved carriageway mesh."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.places.sources import decode_vector
from outshine.vegetation.plant_sites import patch_density

from .ground_surface import at_grade_width, partition_triangles, route_area

SALT_ROAD = "salt-bound aggregate road"
SAND_ACCESS = "compacted sand access"
PALE_GRAVEL = "pale compacted gravel"
LOOSE_GRAVEL = "pale loose gravel"
MINERAL_ROAD_BLENDS = {SALT_ROAD: "sand", SAND_ACCESS: "sand"}
SHOULDER_BREAKS_M = (0.24, 0.63, 1.22)
GRAVEL_APRON_M = 7.8


def supports_mineral_profile(profile, tags):
    if tags.get("class") in {"path", "track"}:
        return False
    allowed = (
        ("unpaved", "compacted", "fine_gravel", "gravel")
        if profile == PALE_GRAVEL
        else (None, "paved")
    )
    return tags.get("surface") in allowed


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
            and supports_mineral_profile(matches[feature["id"]], feature["properties"])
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


def gravel_apron_weights(source, vertices, tread, seed):
    xy = np.asarray(vertices)[:, :2]
    distance = shapely.distance(shapely.points(xy), tread)
    drift = patch_density(source, xy, seed, scale=0.62)
    width = GRAVEL_APRON_M * (0.81 + 0.36 * drift)
    t = np.clip(distance / width, 0, 1)
    soil = t * t * (3 - 2 * t)
    scatter = patch_density(source, xy, seed ^ 0x8714, scale=0.19)
    exposed = np.minimum(t / 0.16, 1) * (1 - soil)
    loose = exposed * np.clip(0.72 * scatter - 0.10, 0, 1)
    return np.column_stack((soil, loose)).astype("f4")


def gravel_apron_draws(source, vertices, faces, name, tread, seed):
    """Spread loose aggregate over adjacent solved ground and retain its heights."""
    if not len(faces):
        return
    xyz, triangles = np.asarray(vertices), np.asarray(faces, dtype=int)
    used = xyz[np.unique(triangles), :2]
    window = shapely.box(*used.min(axis=0), *used.max(axis=0))
    apron = tread.buffer(1.17 * GRAVEL_APRON_M, quad_segs=4).intersection(window)
    if apron.is_empty:
        yield name, vertices, faces, None
        return
    breaks = [
        tread.buffer(GRAVEL_APRON_M * fraction, quad_segs=4).boundary.intersection(
            window
        )
        for fraction in (0, 0.20, 0.42, 0.65, 0.85)
    ]
    for material, points, indices in partition_triangles(
        xyz,
        triangles,
        np.zeros(len(triangles), dtype=int),
        (name, PALE_GRAVEL),
        {1: apron},
        breaks=breaks,
    ):
        weights = (
            gravel_apron_weights(source, points, tread, seed)
            if material == PALE_GRAVEL
            else None
        )
        yield material, points, indices, weights


def mineral_road_draws(source, vertices, faces, road, sand, profiles, seed):
    profiles = {name: area for name, area in profiles.items() if name != PALE_GRAVEL}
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
