"""Seasonal graminoids and cypresses in mapped Florida wetlands."""

from functools import cache, partial

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.materials.palette import SURFACES
from outshine.terrain.exposure import TerrainExposure
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.landscape_cover import (
    LANDSCAPE_MATERIALS,
    CoverDetail,
    LandscapeCover,
    raster_window,
    reserved_routes,
    smooth_ramp,
)
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.taxodium.distichum import (
    DWARF_PROFILE,
    POND_CYPRESS_TAXON_ID,
    PROFILE,
    TAXON_ID,
    bald_cypress,
    dwarf_pond_cypress,
    foliage_in_season,
)

NWI_CYPRESS_SCRUB = ("PFO2/SS2C", "PSS2/EM5C")
GLADES_MARSH = frozenset(
    (
        "FL-CLC-4:2125",
        *(f"FL-CLC-4:2125|USFWS-NWI:{code}" for code in NWI_CYPRESS_SCRUB),
    )
)
CYPRESS_SCRUB = frozenset(
    f"FL-CLC-4:{unit}|USFWS-NWI:{code}"
    for unit in ("2112", "2125")
    for code in NWI_CYPRESS_SCRUB
)
CYPRESS_FOREST = frozenset(("FL-CLC-4:2211",))
MARSH_GROUND = ("ground", "wetland", "grass", "meadow", "scrub", "forest floor")
FRESH = "marsh grass blades"
STRAW = "marsh straw blades"
REACH_M = 67.0
DETAIL_REACH_M = 108.0
DETAIL_CELLS_PER_DEGREE = 128000


def surveyed_wetland(cover, xy, classes):
    lon, lat = cover.coordinates(xy)
    indices, _ = cover.atlas.observed_cells(lat, lon)
    matches = cover.atlas.observation_mask(indices, classes)
    for name, geometry in cover.overrides:
        if name in (None, "water", "settlement"):
            matches &= ~shapely.intersects_xy(geometry, *xy.T)
    return matches


def marsh_patch(source, xy, seed):
    stands = patch_density(source, xy, seed ^ 0xE442, scale=2.1)
    gaps = patch_density(source, xy, seed ^ 0x35FF, scale=0.38)
    return smooth_ramp(0.75 * stands + 0.25 * gaps, 0.20, 0.72)


def straw_fraction(month):
    return (0.64, 0.72, 0.70, 0.57, 0.45, 0.36, 0.30, 0.27, 0.30, 0.36, 0.44, 0.55)[
        month - 1
    ]


def glades_landscape(cover, seed):
    coarse = glades_colour(cover, seed)
    if coarse is None:
        return None
    fine = glades_colour(cover, seed, detailed=True)
    return LandscapeCover(
        *coarse,
        LANDSCAPE_MATERIALS | {"wetland", "forest floor", "regional wood"},
        CoverDetail(*fine, (67.0, 94.0)) if fine is not None else None,
    )


def cypress_floor_exposure(cover, seed):
    window = raster_window(
        cover, "observed_vegetation", reach_m=250.0, cells_per_degree=56000
    )
    if window is None:
        return None
    points, pitch, _ = window
    xy = points.reshape(-1, 2)
    forest = surveyed_wetland(cover, xy, CYPRESS_FOREST)
    if not forest.any():
        return None
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    routes = reserved_routes(cover.source, xy, pitch, bounds)
    shape = points.shape[:2]
    wetland = (forest & ~routes).reshape(shape)
    edge = gaussian_filter(wetland.astype("f4"), 1.05, mode="constant")
    weight = smooth_ramp(edge.ravel(), 0.14, 0.91)
    covered = (weight > 0) & ~routes
    variation = patch_density(cover.source, xy[covered], seed ^ 0x4251, scale=1.32)
    distance = np.linalg.norm(xy[covered], axis=1)
    weight[covered] *= (0.79 + 0.21 * variation) * (
        1 - smooth_ramp(distance, 180.0, 242.0)
    )
    weight[~covered] = 0
    return TerrainExposure(weight.reshape(shape), points[0, 0], pitch)


def glades_colour(cover, seed, *, detailed=False):
    if detailed:
        window = raster_window(
            cover,
            "observed_vegetation",
            reach_m=DETAIL_REACH_M,
            cells_per_degree=DETAIL_CELLS_PER_DEGREE,
        )
    else:
        window = raster_window(cover, "observed_vegetation")
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    marsh = surveyed_wetland(cover, xy, GLADES_MARSH)
    cypress = surveyed_wetland(cover, xy, CYPRESS_FOREST)
    scrub = surveyed_wetland(cover, xy, CYPRESS_SCRUB) & ~marsh
    allowed = marsh | cypress | scrub
    if not allowed.any():
        return None
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    allowed &= ~reserved_routes(cover.source, xy, pitch, bounds)
    selected = xy[allowed]
    cover_fraction = 0.43 + 0.51 * marsh_patch(cover.source, selected, seed)
    fresh, straw = (np.asarray(SURFACES[name][0]) for name in (FRESH, STRAW))
    dry = straw_fraction(cover.month)
    mottling = patch_density(cover.source, selected, seed ^ 0xFD18, scale=0.8)
    dry = np.clip(dry + 0.44 * (mottling - 0.5), 0, 1)
    graminoids = fresh + dry[:, None] * (0.82 * straw - fresh)
    substrate = np.array([0.068, 0.054, 0.038])
    rgb = substrate + cover_fraction[:, None] * (graminoids - substrate)
    weights = 0.69 + 0.26 * cover_fraction
    forest = cypress[allowed]
    litter = np.array([0.072, 0.057, 0.045])
    mud = np.array([0.036, 0.031, 0.027])
    rgb[forest] = mud + mottling[forest, None] * (litter - mud)
    weights[forest] = 0.74
    low_woods = scrub[allowed]
    marl = np.array([0.111, 0.102, 0.084])
    exposed = substrate + mottling[low_woods, None] * (marl - substrate)
    grass_fraction = 0.13 + 0.53 * cover_fraction[low_woods, None]
    rgb[low_woods] = exposed + grass_fraction * (graminoids[low_woods] - exposed)
    fields = np.zeros((len(xy), 4))
    fields[allowed, :3] = rgb * weights[:, None]
    fields[allowed, 3] = weights
    fields = fields.reshape(*points.shape[:2], 4)
    if not detailed:
        fields = gaussian_filter(fields, (0.8, 0.8, 0), mode="constant")
    fields[[0, -1], :, :] = 0
    fields[:, [0, -1], :] = 0
    return np.round(255 * fields).astype(np.uint8), transform


@cache
def wetland_tuft(variant, detail):
    mesh = graminoid_tuft_mesh(
        84131 + variant * 73,
        blades=14 if detail else 7,
        segments=4 if detail else 2,
        length_m=(0.39, 0.97),
        width_m=(0.008, 0.018),
    )
    vertices = mesh["vertices"] * [1.44, 1.44, 1.0]
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    return (vertices, mesh["faces"]), radius


def wetland_graminoids(cover, surfaces, eye, seed):
    lon, lat = cover.coordinates(np.array([eye[:2] - REACH_M, eye[:2] + REACH_M]))
    if not any(
        cover.atlas.evidence_windows(
            (lon[0], lat[0], lon[1], lat[1]), "observed_vegetation"
        )
    ):
        return
    sites = list(
        tile_sites(
            cover.source, eye[:2], REACH_M, seed ^ 0xF061, density=15, cell_size=3
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    marsh = surveyed_wetland(cover, xy, GLADES_MARSH)
    cypress = surveyed_wetland(cover, xy, CYPRESS_FOREST)
    scrub = surveyed_wetland(cover, xy, CYPRESS_SCRUB) & ~marsh
    selected = marsh | cypress | scrub
    scrub = scrub[selected]
    xy, marks, cypress = xy[selected], marks[selected], cypress[selected]
    patch = marsh_patch(cover.source, xy, seed)
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    fade = 1.0 - 0.79 * smooth_ramp(distance, 11, 47)
    frequency = np.where(cypress, 0.008 + 0.19 * patch**2.8, 0.27 + 0.62 * patch)
    frequency[scrub] = 0.12 + 0.58 * patch[scrub]
    present = marks[:, 2] < frequency * fade
    marks = np.column_stack(
        (marks, np.where(cypress, 0.49, np.where(scrub, 0.74, 1.0)))
    )
    rooted = rooted_open_sites(
        cover,
        surfaces,
        eye[:2],
        REACH_M,
        xy[present],
        marks[present],
        materials=MARSH_GROUND,
    )
    if rooted is None:
        return
    xy, marks, heights, clearance = rooted
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    tallness = 0.58 + 0.70 * np.mod(11 * marks[:, 0], 1)
    tallness *= marks[:, 3]
    tallness *= 1.0 - smooth_ramp(distance, 45, REACH_M)
    forms = np.floor(marks[:, 0] * 4).astype(int)
    angles = 2 * np.pi * marks[:, 1]
    dry = np.mod(13 * marks[:, 0], 1) < straw_fraction(cover.month)
    detailed = np.mod(31 * marks[:, 1], 1) >= smooth_ramp(distance, 12, 25)
    anchors = np.column_stack((xy, heights))
    for variant in np.unique(forms):
        _, radius = wetland_tuft(int(variant), True)
        for detail, region in ((True, detailed), (False, ~detailed)):
            mesh, _ = wetland_tuft(int(variant), detail)
            size = np.minimum(tallness, (clearance - 0.012) / radius)
            eligible = (forms == variant) & region & (size > 0.20)
            for material, phase in ((FRESH, ~dry), (STRAW, dry)):
                keep = eligible & phase
                if keep.any():
                    yield (
                        material,
                        *scatter_mesh(mesh, anchors[keep], angles[keep], size[keep]),
                    )


@cache
def cypress_stand(leaf_on, dwarf):
    if dwarf:
        return ObservedPlant(
            POND_CYPRESS_TAXON_ID,
            DWARF_PROFILE,
            CYPRESS_SCRUB,
            partial(dwarf_pond_cypress, leaf_on=leaf_on),
            reach=175.0,
            spacing=1.9,
            candidates_m2=0.15,
            patch_m=5.0,
            fine_reach=19.0,
            salt=0x4C81,
            scale=(0.74, 1.14),
            burial_m=0.012,
        )
    return ObservedPlant(
        TAXON_ID,
        PROFILE,
        CYPRESS_FOREST,
        partial(bald_cypress, leaf_on=leaf_on),
        reach=207.0,
        spacing=3.7,
        candidates_m2=0.027,
        patch_m=6.0,
        fine_reach=26.0,
        salt=0xAA7A,
        scale=(0.73, 1.16),
        burial_m=0.015,
    )


def cypress_batches(cover, surfaces, eye_xy, seed, *, dwarf=False):
    plant = cypress_stand(foliage_in_season(cover.month), dwarf)
    halo = plant.reach + plant.spacing
    lon, lat = cover.coordinates(np.array([eye_xy - halo, eye_xy + halo]))
    if not any(
        cover.atlas.evidence_windows(
            (lon[0], lat[0], lon[1], lat[1]), "observed_vegetation"
        )
    ):
        return
    sites = list(
        tile_sites(
            cover.source,
            eye_xy,
            halo,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=7,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    suitable = surveyed_wetland(cover, xy, plant.units)
    xy, marks = xy[suitable], marks[suitable]
    lon, lat = cover.coordinates(xy)
    patch = patch_density(cover.source, xy, seed ^ plant.salt, scale=plant.patch_m)
    active = cover.atlas.native_mask(lat, lon, plant.taxon)
    frequency = 0.32 + 0.59 * patch
    if dwarf:
        prairie = surveyed_wetland(cover, xy, GLADES_MARSH)
        frequency = np.where(prairie, 0.033 + 0.23 * patch**2, 0.11 + 0.64 * patch**2)
    active &= marks[:, 2] < frequency
    yield from rooted_woody_batches(
        cover,
        plant,
        surfaces,
        eye_xy,
        halo,
        xy[active],
        marks[active],
        minimum_fit=0.67,
        overhang=True,
        materials=MARSH_GROUND,
    )
