"""Low evergreen scrub in the Mediterranean woodlands and forests ecoregion."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_shrubs import shrub_mesh
from outshine.vegetation.woodland_sites import spaced_sites

MEDITERRANEAN_WOODLANDS = 798
MAQUIS_PROFILE = "mediterranean-maquis-2"
MAQUIS_WOOD = "maquis wood"
MAQUIS_LEAVES = "maquis evergreen leaves"
REACH_M = 160.0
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
    plant = PlantPlan(
        37281 + form * 193, (stem, scaffolds, branches, shoots), (blade,)
    )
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
