"""Conservative ground vegetation on solved supports between regional recipes."""

from dataclasses import dataclass
from functools import cache
from math import cos, pi

import numpy as np
import shapely

from outshine.terrain.land_cover import COVER_PRIORITY, cover_material
from outshine.terrain.rock_support import rock_support
from outshine.vegetation.atlas import DESERT_BIOME
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.grass_cover import GRASS_REACH_M, rooted_blades
from outshine.vegetation.grass_season import dry_herb_fields
from outshine.vegetation.observed_low import (
    CURED_GROUND_FORB,
    DRY_GROUND_FORB,
    FORB_LEAVES,
    forb_clump,
)
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.water.shore_grade import smoothstep

REACH_M = 54.0
CANDIDATE_ROOTS_M2 = 6.0
GROUND_MATERIALS = ("ground", "scrub")
DRY_BIOMES = (2, 7, 12, DESERT_BIOME)
MESIC_BIOMES = (1, 4, 5, 6, 9, 11, 14)
TEMPERATE_SWARD_BIOMES = (4, 5, 8)
DRY_GRASS_ABUNDANCE = 0.64
MESIC_GRASS_ABUNDANCE = 0.88
OPEN_CODES = {"grass": 30, "meadow": 30, "scrub": 20}


def ground_detail_route(path):
    if path is None:
        return None
    xy = path[:, :2]
    return shapely.LineString(xy) if len(xy) > 1 else shapely.Point(xy[0])


def ground_detail_distance(xy, eye_xy, route):
    if route is None:
        return np.linalg.norm(xy - eye_xy, axis=1)
    return shapely.distance(shapely.points(xy), route)


def ground_geometry_share(distance):
    return smoothstep(np.clip((REACH_M - distance) / 31, 0, 1))


def open_grass_probability(codes, abundance):
    return abundance * np.select([codes == 30, codes == 20], [0.92, 0.51])


@dataclass(frozen=True)
class GroundVegetationPrior:
    """Version 1 fallback for cover, stature and seasonal colour."""

    grass: float
    unknown_grass: float
    moss: float
    straw: float
    stone_moisture: float
    sward: float = 0.0

    @classmethod
    def from_site(cls, latitude, time, biome, *, elevation_m=0.0):
        poleward = smoothstep(np.clip((abs(latitude) - 48) / 22, 0, 1))
        seasonal = smoothstep(np.clip((abs(latitude) - 22) / 24, 0, 1))
        alpine = smoothstep(np.clip((elevation_m - 1800) / 2400, 0, 1))
        offset = 6 if latitude < 0 else 0
        winter = (1 + cos(pi * (time.month - 1 - offset) / 6)) / 2
        if biome == DESERT_BIOME:
            return cls(0.14, 0.0, 0.019, 0.82, 0.14)
        if biome in DRY_BIOMES:
            return cls(
                DRY_GRASS_ABUNDANCE, 0.039 * (1 - alpine), 0.085,
                0.40 + 0.28 * seasonal * winter, 0.42,
            )
        stone_moisture = 0.84 if biome in MESIC_BIOMES else 0.54
        abundance = MESIC_GRASS_ABUNDANCE - 0.64 * poleward
        sward = 0.0
        if biome in TEMPERATE_SWARD_BIOMES:
            sward = smoothstep(np.clip(
                (abundance - DRY_GRASS_ABUNDANCE) / (MESIC_GRASS_ABUNDANCE - DRY_GRASS_ABUNDANCE),
                0, 1,
            ))
        return cls(
            abundance,
            0.075 * (1 - max(poleward, alpine)),
            0.26 - 0.14 * poleward,
            0.16 + 0.56 * seasonal * winter,
            stone_moisture,
            sward,
        )


def ground_codes(source, regional, xy, footprint, *, woodland_openings=None):
    codes = np.zeros(len(xy), dtype=np.uint8)
    if regional is not None:
        lon, lat = regional.coordinates(xy)
        codes, _ = regional.atlas.land_cells(lat, lon)

    overlays = []
    boundary = footprint.envelope
    for layer, geometry, tags in source.features:
        if layer in ("landcover", "landuse") and geometry.intersects(boundary):
            name = cover_material(layer, tags)
            if name is not None:
                overlays.append((name, geometry))
    openings = (
        None if woodland_openings is None else shapely.intersects_xy(woodland_openings, *xy.T)
    )
    for name, geometry in sorted(overlays, key=lambda row: COVER_PRIORITY[row[0]]):
        selected = shapely.intersects_xy(geometry, *xy.T)
        if name == "wood" and openings is not None:
            selected &= ~openings
        codes[selected] = OPEN_CODES.get(name, 255)
    return codes


@cache
def default_tuft(short, variant):
    mesh = graminoid_tuft_mesh(
        0x627D + variant, 5 if short else 9, 2 if short else 4,
        length_m=(0.09, 0.22) if short else (0.16, 0.39),
        width_m=(0.0035, 0.008),
    )
    return mesh["vertices"], mesh["faces"]


def mapped_sward_batches(
    source, surfaces, eye, seed, prior, regional, blocked, exclude, *,
    straw, snow_depth_m=0.0, woodland_openings=None,
):
    """Root the low layer of a sward when atlas grass is fitted as generic soil."""
    if regional is None or regional.green_cover is not None or prior.sward == 0:
        return
    support = rock_support(surfaces, eye[:2], GRASS_REACH_M, blocked, materials=GROUND_MATERIALS)
    if support is None:
        return
    height_at, domain = support
    # Provide room for the spread of the short blades behind the fitted edge.
    footprint = domain.buffer(-0.20)
    if footprint.is_empty:
        return

    def excluded(xy):
        land = ground_codes(source, regional, xy, footprint, woodland_openings=woodland_openings)
        return (land != 30) | exclude(xy)

    yield from rooted_blades(
        height_at, source, eye, seed, exclude=excluded, density=lambda _: prior.sward,
        seasonal_straw=straw, footprint=footprint, snow_depth_m=snow_depth_m,
    )


def grass_batches(
    source, surfaces, eye, seed, prior, regional, blocked, exclude, *,
    snow_depth_m=0.0, woodland_openings=None, dry_herbs=False, detail_path=None,
):
    centre, reach = eye[:2], REACH_M
    route = ground_detail_route(detail_path) if dry_herbs else None
    if route is not None:
        path = detail_path[:, :2]
        centre = path.mean(axis=0)
        reach += np.linalg.norm(path - centre, axis=1).max()
    support = rock_support(surfaces, centre, reach, blocked, materials=GROUND_MATERIALS)
    if support is None:
        return
    heights_at, domain = support
    sites = list(tile_sites(
        source, centre, reach, seed ^ 0xC773, density=CANDIDATE_ROOTS_M2, cell_size=3,
        footprint=domain,
    ))
    if not sites:
        return
    xy, marks = (np.concatenate(parts) for parts in zip(*sites, strict=True))
    codes = ground_codes(source, regional, xy, domain, woodland_openings=woodland_openings)
    probability = open_grass_probability(codes, prior.grass)
    probability[codes == 0] = prior.unknown_grass
    if regional is not None and (observation := regional.observed_green(xy)) is not None:
        green, confidence = observation
        probability += confidence * (0.92 * green - probability)
    allowed = probability > marks[:, 2]
    allowed[allowed] = ~exclude(xy[allowed])
    xy, marks, probability = xy[allowed], marks[allowed], probability[allowed]
    if not len(xy):
        return
    if dry_herbs:
        coverage, dry_share, forb_share = dry_herb_fields(source, xy, seed, prior.straw)
    else:
        patch = patch_density(source, xy, seed ^ 0x6C2D, scale=1.25)
        coverage = 0.14 + 0.86 * patch**1.6
    distance = ground_detail_distance(xy, eye[:2], route)
    fade = ground_geometry_share(distance)
    height = heights_at(xy)
    east = heights_at(xy + [0.24, 0])
    north = heights_at(xy + [0, 0.24])
    slope = np.hypot(east - height, north - height) / 0.24
    rooting = 1 - smoothstep(np.clip((slope - 0.60) / 0.95, 0, 1))
    if regional is not None and regional.low_mixture:
        _, confidence = regional.observed_green(xy)
        observed_steep = 1 - smoothstep(np.clip((slope - 0.93) / 1.12, 0, 1))
        rooting += confidence * (observed_steep - rooting)
    room = shapely.distance(domain.boundary, shapely.points(xy))
    kept = marks[:, 2] < probability * fade * rooting * coverage
    kept &= np.isfinite(height) & (room > 0.10)
    if not kept.any():
        return
    xy, marks, distance, height, room = (
        values[kept] for values in (xy, marks, distance, height, room)
    )
    short = (marks[:, 0] < 0.38) | (distance > 24)
    variants = np.floor(marks[:, 1] * 3).astype(int)
    scale = 0.62 + 0.68 * np.mod(marks[:, 0] * 11, 1)
    if dry_herbs:
        dry_share, forb_share = dry_share[kept], forb_share[kept]
    else:
        dry_share = prior.straw
        forb_share = (
            regional.forb_share(xy, seed) if regional is not None and regional.low_mixture else 0
        )
    straw = np.mod(marks[:, 1] * 17, 1) < dry_share
    anchors = np.column_stack((xy, height - snow_depth_m))
    turn = marks[:, 0] * 2 * np.pi
    forbs = np.mod(31 * marks[:, 0], 1) < forb_share
    graminoids = (
        ("grass blades", ~(straw | forbs)),
        ("steppe straw blades", straw & ~forbs),
    )
    herbs = (
        ((DRY_GROUND_FORB, forbs & ~straw), (CURED_GROUND_FORB, forbs & straw))
        if dry_herbs else ((FORB_LEAVES, forbs),)
    )
    for short_form in (True, False):
        for variant in np.unique(variants[short == short_form]):
            variant_sites = (short == short_form) & (variants == variant)
            tuft = default_tuft(short_form, int(variant))
            if dry_herbs:
                tuft = tuft[0] * (1.22, 1.22, 0.48), tuft[1]
            forb = forb_clump(short_form, int(variant), dry_ground=dry_herbs)
            forms = [(name, mask, tuft) for name, mask in graminoids]
            forms += [(name, mask, forb) for name, mask in herbs]
            for name, colour, shape in forms:
                group = variant_sites & colour
                if not group.any():
                    continue
                vertices, _ = shape
                reach = np.linalg.norm(vertices[:, :2], axis=1).max()
                group &= (vertices[:, 2].max() * scale > snow_depth_m) & (room > reach * scale)
                if group.any():
                    yield name, *scatter_mesh(shape, anchors[group], turn[group], scale[group])
