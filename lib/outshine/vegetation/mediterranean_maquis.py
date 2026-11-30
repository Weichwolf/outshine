"""Low evergreen scrub in the Mediterranean woodlands and forests ecoregion."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.woodland_shrubs import shrub_mesh
from outshine.vegetation.woodland_sites import spaced_sites

MEDITERRANEAN_WOODLANDS = 798
MAQUIS_PROFILE = "mediterranean-maquis-2"
MAQUIS_WOOD = "maquis wood"
MAQUIS_LEAVES = "maquis evergreen leaves"
MAQUIS_GRASS = "maquis green grass"
MAQUIS_STRAW = "maquis dry grass"
REACH_M = 160.0
FLOOR_REACH_M = 66.0
SPACING_M = 0.90
FORMS = 4
RESERVED = {
    None,
    "water",
    "settlement",
    "field soil",
    "green crop",
    "dry crop",
    "vineyard",
    "orchard",
    "wetland",
    "quarry",
    "sand",
    "ice",
    "bare rock",
    "scree",
}


def maquis_habitat(cover, xy):
    lon, lat = cover.coordinates(xy)
    land, ecoregion = cover.atlas.land_cells(lat, lon)
    region = ecoregion == MEDITERRANEAN_WOODLANDS
    strength = np.where(land == 20, 0.85, 0.0)
    excluded = np.isin(land, (40, 50, 70, 80, 90, 95, 100))
    if not region.any():
        return np.zeros(len(xy))
    for name, footprint in cover.overrides:
        if name not in RESERVED and name not in ("scrub", "wood"):
            continue
        selected = region & shapely.intersects_xy(footprint, *xy.T)
        if name == "scrub":
            strength[selected] = 0.85
        elif name == "wood":
            sparse = selected & (land == 30)
            strength[sparse] = np.maximum(strength[sparse], 0.36)
        elif name in RESERVED:
            excluded |= selected
    return np.where(region & ~excluded, strength, 0)


def maquis_floor_patches(cover, xy, seed):
    """Infer open soil gaps and grass clumps within mapped scrub habitat."""
    fraction = np.zeros(len(xy))
    habitat = maquis_habitat(cover, xy)
    present = habitat > 0
    if not present.any():
        return fraction
    points = xy[present]
    source = cover.source
    broad = patch_density(source, points, seed ^ 0x4120, scale=2.6)
    fine = patch_density(source, points, seed ^ 0x2D57, scale=0.51)
    patch = smooth_ramp(0.57 * broad + 0.43 * fine, 0.38, 0.73)
    offsets = np.array([[4, 0], [-4, 0], [0, 4], [0, -4]])
    east, west, north, south = source.height(
        (points[None, :, :] + offsets[:, None, :]).reshape(-1, 2)
    ).reshape(4, -1)
    slope = np.hypot(east - west, north - south) / 8
    foothold = np.where(np.isfinite(slope), 1 - smooth_ramp(slope, 0.52, 1.20), 0)
    openings = 1 - 0.28 * habitat[present]
    fraction[present] = patch * foothold * openings
    return fraction


def mediterranean_grass_sites(cover, surfaces, eye, seed, patches):
    reach = FLOOR_REACH_M
    sites = list(
        tile_sites(
            cover.source, eye[:2], reach, seed ^ 0x9B43, density=5.0, cell_size=4
        )
    )
    if not sites:
        return None
    xy, marks = (np.concatenate(values) for values in zip(*sites, strict=True))
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    fade = 1 - 0.85 * smooth_ramp(distance, 16, 58)
    fade *= 1 - smooth_ramp(distance, 49, reach)
    patch = patches(cover, xy, seed)
    selected = marks[:, 2] < patch * fade
    supported = rooted_open_sites(
        cover,
        surfaces,
        eye[:2],
        reach,
        xy[selected],
        marks[selected],
        materials=SOIL_MATERIALS,
    )
    if supported is None:
        return None
    xy, marks, height, clearance = supported
    tall = marks[:, 1] < 0.23
    return xy, marks, height, clearance, tall


@cache
def maquis_grass(tall, detailed):
    seed = 52981 if tall else 0x7A4F
    full_blades = 46 if tall else 21
    blades = full_blades if detailed else (17 if tall else 8)
    mesh = graminoid_tuft_mesh(
        seed,
        blades,
        5 if detailed else 3,
        length_m=(0.33, 0.88) if tall else (0.15, 0.36),
        width_m=(0.004, 0.007),
    )
    vertices = mesh["vertices"]
    rng = np.random.default_rng(seed ^ 0x7DC3)
    index = mesh["blade_index"]
    along = mesh["uv"][:, 1]
    heading = index * 2.399963 + rng.uniform(-0.34, 0.34, full_blades)[index]
    splay = rng.uniform(0.12, 1, full_blades)[index]
    spread, droop = (0.43, 0.36) if tall else (0.21, 0.15)
    outward = np.column_stack((np.cos(heading), np.sin(heading)))
    vertices[:, :2] += outward * (splay * (0.025 + spread * along**1.2))[:, None]
    vertices[:, 2] = np.maximum(vertices[:, 2] - droop * splay * along**2, -0.014)
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    return (vertices, mesh["faces"]), radius


def mediterranean_grass_batches(
    cover, surfaces, eye, seed, *, snow_depth_m=0.0, patches=maquis_floor_patches
):
    sites = mediterranean_grass_sites(cover, surfaces, eye, seed, patches)
    if sites is None:
        return
    xy, marks, height, clearance, tall = sites
    mark = marks[:, 0]
    details = np.linalg.norm(xy - eye[:2], axis=1) < 24
    scales = 0.65 + 0.57 * np.mod(mark * 13, 1)
    summer = np.cos((cover.month - 8) * (2 * np.pi / 12))
    dry = np.mod(mark * 11, 1) < 0.31 + 0.16 * summer
    angles = 2 * np.pi * mark
    anchors = np.column_stack((xy, height - snow_depth_m - 0.009))
    for large in (False, True):
        for detailed in (False, True):
            geometry, radius = maquis_grass(large, detailed)
            fitted = np.minimum(scales, (clearance - 0.012) / radius)
            exposed = fitted * geometry[0][:, 2].max() > snow_depth_m + 0.009
            present = (
                (tall == large) & (details == detailed) & exposed & (fitted >= 0.42)
            )
            for material, states in ((MAQUIS_GRASS, ~dry), (MAQUIS_STRAW, dry)):
                draw = present & states
                if draw.any():
                    yield (
                        material,
                        *scatter_mesh(
                            geometry, anchors[draw], angles[draw], fitted[draw]
                        ),
                    )


@cache
def maquis_shrub(form, detailed):
    vigor = (0.79, 1.0, 1.20, 1.37)[form]
    stem = AxisLevel(1, 0.24 * vigor, 0.044, 0.015, bend=0.26)
    scaffolds = AxisLevel(
        branches=11,
        length=0.93 * vigor,
        base_radius=0.023,
        tip_radius=0.0054,
        radius_parent_ratio=0.71,
        first=0.05,
        last=0.83,
        angle=(1.24, 1.12, 0.91, 1.32)[form],
        angle_tip=0.66,
        angle_variation=0.25,
        azimuth_variation=0.49,
        upward_bias=0.18,
        bend=0.44,
        length_shape="rounded",
    )
    branches = AxisLevel(
        branches=9,
        length=0.43 * vigor,
        base_radius=0.005,
        tip_radius=0.0014,
        radius_parent_ratio=0.60,
        first=0.32,
        last=0.98,
        angle=1.08,
        angle_tip=0.66,
        azimuth_variation=0.83,
        bend=0.32,
        upward_bias=0.19,
        length_shape="rounded",
        leaf_first=0.40,
        leaf_internode=0.028,
        leaf_sky_alignment=0.36,
        arrangement="distichous",
    )
    shoots = AxisLevel(
        branches=4,
        length=0.19 * vigor,
        base_radius=0.0016,
        tip_radius=0.00048,
        radius_parent_ratio=0.60,
        first=0.24,
        last=0.96,
        angle=1.04,
        azimuth_variation=0.62,
        bend=0.37,
        tip_scale=0.72,
        leaf_first=0.16,
        leaf_internode=0.020,
        leaf_sky_alignment=0.33,
        arrangement="opposite",
    )
    blade = Blade(
        length=(0.060, 0.052, 0.050, 0.055)[form],
        width=(0.034, 0.029, 0.030, 0.026)[form],
        widest=0.55,
        lobes=0,
        base_fill=0,
        fold=0.31,
        petiole=0,
    )
    plant = PlantPlan(37281 + form * 193, (stem, scaffolds, branches, shoots), (blade,))
    return shrub_mesh(
        plant, MAQUIS_WOOD, MAQUIS_LEAVES, 2, leaf_group=0 if detailed else 38
    )


def maquis_batches(cover, surfaces, eye, seed):
    halo = REACH_M + SPACING_M
    sites = list(
        tile_sites(cover.source, eye, halo, seed ^ 0xA14F, density=0.20, cell_size=8)
    )
    if not sites:
        return
    xy, marks = (np.concatenate(values) for values in zip(*sites, strict=True))
    patches = patch_density(cover.source, xy, seed ^ 0xE828, scale=2.35)
    selected = marks[:, 2] < maquis_habitat(cover, xy) * (0.22 + 0.78 * patches)
    supported = rooted_open_sites(
        cover,
        surfaces,
        eye,
        halo,
        xy[selected],
        marks[selected],
        materials=SOIL_MATERIALS,
    )
    if supported is None:
        return
    xy, marks, heights, clearance = supported
    distance = np.linalg.norm(xy - eye, axis=1)
    scales = 0.61 + 0.82 * np.mod(13 * marks[:, 0], 1)
    forms = np.floor(FORMS * np.mod(17 * marks[:, 0], 1)).astype(int)
    radii = np.asarray(
        [
            max(maquis_shrub(form, detailed)[1] for detailed in (False, True))
            for form in range(FORMS)
        ]
    )
    allowed = clearance > radii[forms] * scales + 0.10
    chosen = np.flatnonzero(allowed)
    active = np.zeros(len(xy), dtype=bool)
    active[chosen[spaced_sites(xy[chosen], marks[chosen, 0], SPACING_M)]] = True
    active &= distance < REACH_M
    detail = distance < 29 * scales
    yaw = 2 * np.pi * marks[:, 1]
    for form in range(FORMS):
        for lod, detailed in enumerate((False, True)):
            group = active & (forms == form) & (detail == detailed)
            if group.any():
                mesh, _ = maquis_shrub(form, detailed)
                poses = np.column_stack(
                    (xy[group], heights[group] - 0.025, yaw[group], scales[group])
                )
                yield MAQUIS_PROFILE, 2 * form + lod, mesh, poses
