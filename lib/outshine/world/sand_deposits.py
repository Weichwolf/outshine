"""Sand profiles selected by surveyed and mapped sediment footprints."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.materials.aeolian_sand import SAND_PROFILES, SandProfile
from outshine.sources.tiles import decode_vector
from outshine.terrain.ground_surface import (
    margin_weights,
    partition_triangles,
    terrain_triangles,
)
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.stand_habitat import polygon_components
from outshine.water.shore_grade import smoothstep

from .regional import tile_rect
from .sources import LocalScene

SAND_COAST_JOIN_M = 0.0001


def sand_deposit(atlas, source, receipts, visible, *, local):
    geographic = np.asarray(visible.bounds).reshape(2, 2) / source.metres
    geographic += (source.lon, source.lat)
    extent = shapely.box(*geographic.ravel())
    origin = shapely.Point(0, 0)

    def project(xy):
        return source.metric(*xy.T)

    def nearest(rows):
        return min(
            (row for row in rows if row[1].intersects(visible)),
            key=lambda row: (not row[1].intersects(local), row[1].distance(origin)),
            default=None,
        )

    observed = nearest(
        (profile, shapely.transform(area, project)) for profile, area in atlas.sand_deposits(extent)
    )
    if observed is None or not observed[1].intersects(local):
        mapped = nearest(mapped_deposits(source, receipts, atlas.sand_tiles))
        if mapped is not None and (observed is None or mapped[1].intersects(local)):
            profile, footprint = mapped
            return SAND_PROFILES[profile], footprint, None
    if observed is not None:
        profile, footprint = observed
        vegetation = dict(atlas.sand_vegetation(extent)).get(profile)
        if vegetation is not None:
            vegetation = shapely.transform(vegetation, project)
        return SAND_PROFILES[profile], footprint, vegetation
    return None, None, None


def observed_sand_cover(features, footprint, vegetation):
    """Preserve mapped sand where dated observations leave its cover unresolved."""
    scoped = shapely.union_all((footprint, vegetation))
    result, legacy, restored = [], [], []
    for layer, geometry, tags in features:
        if layer == "landcover" and tags.get("class") == "sand" and scoped.intersects(geometry):
            geometry = shapely.make_valid(geometry)
            remaining = polygon_components(geometry.difference(vegetation))
            legacy.extend(remaining)
            restored.extend(polygon_components(geometry.intersection(vegetation)))
            result.extend((layer, area, tags) for area in remaining)
        else:
            result.append((layer, geometry, tags))
    before = shapely.union_all(legacy)
    extra = footprint.difference(before).difference(vegetation)
    result.extend(
        ("landcover", area, {"class": "sand"}) for area in polygon_components(extra)
    )
    result.extend(
        ("landcover", area, {"class": "grass"})
        for area in polygon_components(shapely.union_all(restored))
    )
    return result, before.union(extra)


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


def sand_at_observed_shore(footprint, changes):
    if footprint is None or not changes:
        return footprint
    for change in changes:
        adjoining = footprint.buffer(0.28)
        extensions = [
            part
            for part in polygon_components(change.dry)
            if part.boundary.intersection(adjoining).length > 0.28
        ]
        # Independently clipped shore and sand boundaries can differ by roundoff.
        # Close that gap where the old sand meets the added dry ground.
        joins = []
        if extensions:
            edge = footprint.buffer(SAND_COAST_JOIN_M, quad_segs=2)
            joins = [
                part.buffer(SAND_COAST_JOIN_M, quad_segs=2).intersection(edge)
                for part in extensions
            ]
        footprint = shapely.union_all((footprint, *extensions, *joins)).difference(
            change.wet
        )
    return footprint


def regional_sand(
    name, vertices, faces, footprint, material, inner_edge=None, *, vegetation=None,
    observed_surfaces=(),
):
    if footprint is None or name not in ("regional soil", "sand", *observed_surfaces):
        yield name, vertices, faces
        return
    batches = (
        partition_substrate(name, vertices, faces, vegetation, "grass")
        if name == "sand" and vegetation is not None else ((name, vertices, faces),)
    )
    for base, points, triangles in batches:
        yield from partition_substrate(base, points, triangles, footprint, material, inner_edge)


def partition_substrate(name, vertices, faces, footprint, material, inner_edge=None):
    if not len(faces):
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


def sand_margin(edge, vertices, width, *, source=None, seed=0, variation_m=0.0):
    points = np.asarray(vertices)[:, :2]
    if not len(points):
        return None
    window = shapely.box(*np.r_[points.min(axis=0) - width, points.max(axis=0) + width])
    nearby = edge.intersection(window)
    if nearby.is_empty:
        return None
    if not variation_m:
        return margin_weights(nearby, points, width)
    distance = shapely.distance(shapely.points(points), nearby)
    modulation = patch_density(source, points, seed, scale=2.4)
    reach = width - variation_m * modulation
    return (1 - smoothstep(np.clip(distance / reach, 0, 1))).astype("f4")


@dataclass(frozen=True)
class SandVegetationMargin:
    profile: SandProfile
    footprint: shapely.Geometry
    source: LocalScene
    seed: int

    @cached_property
    def band(self):
        return self.footprint.buffer(
            self.profile.vegetation_margin_m, quad_segs=3
        ).difference(self.footprint)

    def sand_fraction(self, xy):
        distance = shapely.distance(shapely.points(xy), self.footprint)
        variation = patch_density(self.source, xy, self.seed, scale=1.6)
        reach = self.profile.vegetation_margin_m * (0.42 + 0.58 * variation)
        t = np.clip(distance / reach, 0, 1)
        return (1 - t * t * (3 - 2 * t)).astype("f4")

    def grass_density(self, xy):
        return 1 - self.sand_fraction(xy)

    def surfaces(self, name, vertices, faces):
        material = self.profile.vegetation_surfaces.get(name)
        if material is None:
            yield name, vertices, faces
            return
        yield from partition_substrate(name, vertices, faces, self.band, material)
