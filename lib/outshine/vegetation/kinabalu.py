"""Exposed summit slabs and sparse dwarf scrub on Mount Kinabalu."""

from functools import cache

import numpy as np

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.open_cover import (
    BOG_GRASS,
    rooted_open_sites,
    tuft_geometry,
)
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.woodland_shrubs import shrub_mesh

KINABALU_ECOREGION = 313
SUMMIT_ELEVATION_M = 3700
SUMMIT_GRANITE = "summit granite"
SUMMIT_GROUND = (
    *SOIL_MATERIALS,
    "scrub",
    "regional soil",
    "regional wood",
    "unpaved path",
)
SITE_REACH_M = 112.0


def summit_mask(atlas, source, xy, heights=None):
    if heights is None:
        heights = source.height(xy)
    summit = heights + source.datum >= SUMMIT_ELEVATION_M
    if summit.any():
        lon, lat = (np.array([source.lon, source.lat]) + xy[summit] / source.metres).T
        _, regions = atlas.land_cells(lat, lon)
        summit[summit] = regions == KINABALU_ECOREGION
    return summit


def summit_surfaces(atlas, source, name, vertices, faces):
    if not len(faces):
        return
    if atlas is not None and name in SUMMIT_GROUND:
        indices = np.asarray(faces, dtype=int)
        centres = np.asarray(vertices)[indices].mean(axis=1)
        bedrock = summit_mask(atlas, source, centres[:, :2], centres[:, 2])
        if bedrock.any():
            yield SUMMIT_GRANITE, vertices, indices[bedrock]
            faces = indices[~bedrock]
    if len(faces):
        yield name, vertices, faces


def sheltered_sites(cover, surfaces, eye, seed):
    source = cover.source
    tiles = list(
        tile_sites(
            source, eye[:2], SITE_REACH_M, seed ^ 0x7E39, density=0.11, cell_size=6
        )
    )
    if not tiles:
        return None
    xy, marks = (np.concatenate(parts) for parts in zip(*tiles, strict=True))
    offsets = [(0, 0), (5, 0), (-5, 0), (0, 5), (0, -5)]
    heights = source.height((xy[:, None] + offsets).reshape(-1, 2)).reshape(-1, 5)
    centre = heights[:, 0]
    neighbours = heights[:, 1:]
    slope = np.hypot(heights[:, 1] - heights[:, 2], heights[:, 3] - heights[:, 4])
    hollow = np.clip((neighbours.mean(axis=1) - centre + 0.05) / 0.33, 0, 1)
    pockets = patch_density(source, xy, seed ^ 0x096B, scale=1.8)
    density = (0.14 + 0.61 * hollow) * (0.08 + 1.56 * pockets**2)
    density *= np.clip(1.15 - slope / 11, 0, 1)
    active = (marks[:, 2] < density) & summit_mask(cover.atlas, source, xy, centre)
    return rooted_open_sites(
        cover,
        surfaces,
        eye[:2],
        SITE_REACH_M,
        xy[active],
        marks[active],
        materials=(*SOIL_MATERIALS, "scrub"),
    )


@cache
def dwarf_shrub(heath, variant):
    forks = 7 if heath else 5
    stem = AxisLevel(
        branches=1,
        length=0.26,
        base_radius=0.013,
        tip_radius=0.004,
        bend=0.30 + 0.13 * variant,
    )
    limbs = AxisLevel(
        branches=forks,
        length=0.66 if heath else 0.86,
        base_radius=0.005,
        tip_radius=0.00065,
        radius_parent_ratio=0.60,
        first=0.09,
        last=0.81,
        angle=1.17,
        angle_tip=0.93,
        upward_bias=0.24,
        bend=0.44,
        length_shape="rounded",
        tip_scale=0.48,
        angle_variation=0.21,
        azimuth_variation=0.63,
    )
    shoots = AxisLevel(
        branches=12 if heath else 10,
        length=0.21,
        base_radius=0.0015,
        tip_radius=0.00035,
        radius_parent_ratio=0.57,
        first=0.29,
        last=0.94,
        angle=0.87,
        bend=0.40,
        leaf_internode=0.009 if heath else 0.012,
        leaf_sky_alignment=0.64,
        arrangement="spiral",
    )
    leaf = Blade(
        length=0.026 if heath else 0.039,
        width=0.010 if heath else 0.015,
        lobes=0,
        widest=0.47,
        fold=0.29,
        petiole=0.0015,
    )
    plan = PlantPlan(5573 + 23 * heath + variant, (stem, limbs, shoots), (leaf,))
    canopy = "alpine heath leaves" if heath else "alpine myrtle leaves"
    return shrub_mesh(plan, "shrub wood", canopy)


def summit_tufts(sites, eye):
    if sites is None:
        return
    xy, marks, heights, clearance = sites
    anchors = np.column_stack((xy, heights - 0.016))
    heading, scale, variants = plant_transforms(marks)
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    for variant in range(3):
        for detailed in (False, True):
            geometry, radius = tuft_geometry(BOG_GRASS, detailed, variant)
            fitted = np.minimum(scale * 0.85, (clearance - 0.015) / radius)
            grass = (marks[:, 0] < 0.27) & (variants == variant)
            grass &= ((distance < 21) == detailed) & (fitted >= 0.25)
            if grass.any():
                yield (
                    "bog grass blades",
                    *scatter_mesh(
                        geometry, anchors[grass], heading[grass], fitted[grass]
                    ),
                )


def plant_transforms(marks):
    heading = 2 * np.pi * np.mod(7 * marks[:, 0], 1)
    scale = 0.40 + 0.70 * np.mod(4 * marks[:, 1], 1)
    variants = np.floor(np.mod(13 * marks[:, 0], 1) * 3).astype(int)
    return heading, scale, variants


def summit_shrubs(sites):
    if sites is None:
        return
    xy, marks, heights, clearance = sites
    anchors = np.column_stack((xy, heights - 0.016))
    heading, scale, variants = plant_transforms(marks)
    group = np.digitize(marks[:, 0], [0.27, 0.69])
    for kind, species in ((1, "summit heath"), (2, "summit myrtle")):
        for variant in range(3):
            selected = (group == kind) & (variants == variant)
            if selected.any():
                products, radius = dwarf_shrub(kind == 1, variant)
                shrubs = selected & (clearance > scale * radius + 0.03)
                if shrubs.any():
                    poses = np.column_stack(
                        (anchors[shrubs], heading[shrubs], scale[shrubs])
                    )
                    yield species, variant, products, poses
