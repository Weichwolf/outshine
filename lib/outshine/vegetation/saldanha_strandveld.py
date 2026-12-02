"""Seasonal flowers and succulent mats on mapped Saldanha strandveld."""

from calendar import monthrange
from dataclasses import dataclass
from functools import cache

import numpy as np
from scipy.ndimage import gaussian_filter

from .fynbos import COMMUNITY_PREFIX
from .landscape_cover import (
    LANDSCAPE_REACH_M,
    CoverDetail,
    LandscapeCover,
    raster_window,
    smooth_ramp,
)
from .open_cover import rooted_open_sites
from .plant_sites import patch_density, scatter_mesh, tile_sites
from .plants.carpobrotus import acinaciformis
from .plants.dimorphotheca import pluvialis

COMMUNITIES = tuple(COMMUNITY_PREFIX + code for code in ("FS2", "FS4"))
COASTAL_BOTANICAL_FALLBACK = {89: "CPP"}
RECIPES = (acinaciformis, pluvialis)
SURFACES = ("ground", "grass", "meadow", "scrub")
REACH_M = 37.0


@cache
def template_radius(recipe, variant):
    return max(
        np.linalg.norm(np.asarray(vertices)[:, :2], axis=1).max()
        for detailed in (False, True)
        for products in recipe.template(variant, detailed)
        for vertices, _ in products.values()
    )


@dataclass(frozen=True, slots=True)
class Strandveld:
    cover: object
    month: float

    @classmethod
    def from_scene(cls, cover, centre, time):
        if cover is None or not any(code in cover.atlas.community_indices for code in COMMUNITIES):
            return None
        lon, lat = cover.coordinates(np.stack((centre - LANDSCAPE_REACH_M, centre + LANDSCAPE_REACH_M)))
        if not cover.atlas.contains_communities((lon[0], lat[0], lon[1], lat[1]), COMMUNITIES):
            return None
        days = monthrange(time.year, time.month)[1]
        return cls(cover, time.month + (time.day - 1) / days)

    @property
    def annual_growth(self):
        return smooth_ramp(self.month, 5.8, 7.6) * (1 - smooth_ramp(self.month, 10.0, 11.2))

    def flowering(self, sun_up):
        clear_day = smooth_ramp(sun_up, 0.12, 0.43)
        spring = smooth_ramp(self.month, 7.7, 8.42)
        perennial = spring * (1 - smooth_ramp(self.month, 10.25, 12.85))
        annual = spring * (1 - smooth_ramp(self.month, 9.7, 10.85))
        return clear_day * np.array((perennial, annual))

    def patches(self, xy, seed):
        cover = self.cover
        lon, lat = cover.coordinates(xy)
        mapped = cover.atlas.community_mask(lat, lon, COMMUNITIES)
        land, _ = cover.land_cells(xy, include_wood=True, include_wetland=True)
        open_ground = np.select((land == 20, land == 30, land == 60), (0.84, 1.0, 0.67))
        selected = mapped & (open_ground > 0)
        fractions = np.zeros((len(xy), 2))
        if not selected.any():
            return fractions
        points = xy[selected]
        broad = patch_density(cover.source, points, seed ^ 0x3CF7, scale=2.6)
        fine = patch_density(cover.source, points, seed ^ 0xBA7D, scale=0.49)
        mosaic = 0.70 * broad + 0.30 * fine
        patch = smooth_ramp(mosaic, 0.27, 0.74)
        fractions[selected] = np.column_stack((
            0.34 * patch,
            self.annual_growth * (0.07 + 0.56 * (1 - patch)) * smooth_ramp(broad, 0.12, 0.34),
        )) * open_ground[selected, None]
        for index, taxon in enumerate(RECIPES):
            fractions[selected, index] *= cover.atlas.native_mask(
                lat[selected], lon[selected], taxon.TAXON_ID,
                regional_fallback=COASTAL_BOTANICAL_FALLBACK,
            )
        return fractions

    def batches(self, surfaces, eye, seed, sun_up):
        sites = list(tile_sites(
            self.cover.source, eye[:2], REACH_M, seed ^ 0x48F9, density=8.0, cell_size=2.0
        ))
        if not sites:
            return
        xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
        fractions = self.patches(xy, seed)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        fractions *= (1 - smooth_ramp(distance, 18, REACH_M))[:, None]
        proposed = marks[:, 2] < fractions.sum(axis=1)
        is_mat = marks[:, 2] < fractions[:, 0]
        rooted = rooted_open_sites(
            self.cover, surfaces, eye[:2], REACH_M, xy[proposed],
            np.column_stack((marks[proposed], is_mat[proposed], distance[proposed])),
            materials=SURFACES,
        )
        if rooted is None:
            return
        points, marks, heights, room = rooted
        anchors = np.column_stack((points, heights - 0.012))
        size = 0.72 + 0.44 * np.mod(11 * marks[:, 1], 1)
        variant = (3 * marks[:, 0]).astype(int)
        angle = 2 * np.pi * np.mod(13 * marks[:, 0], 1)
        detail = marks[:, 4] < 10.5 * size
        strength = self.flowering(sun_up)
        for index, recipe in enumerate(RECIPES):
            permitted = marks[:, 3] == (index == 0)
            flowering = np.mod(29 * marks[:, 1], 1) < strength[index]
            for choice in range(3):
                for detailed in (False, True):
                    active = permitted & (variant == choice) & (detail == detailed)
                    if not active.any():
                        continue
                    foliage, bloom = recipe.template(choice, detailed)
                    active &= room > template_radius(recipe, choice) * size + 0.035
                    for group, products in ((active, foliage), (active & flowering, bloom)):
                        if not group.any():
                            continue
                        for name, mesh in products.items():
                            yield name, *scatter_mesh(
                                tuple(map(np.asarray, mesh)), anchors[group], angle[group], size[group]
                            )

    def raster(self, seed, sun_up, reach, size):
        window = raster_window(self.cover, reach_m=reach, cells_per_degree=size)
        if window is None:
            return None
        points, _, transform = window
        fractions = self.patches(points.reshape(-1, 2), seed) * (2.08, 1.34)
        coverage = fractions.sum(axis=1)
        if not coverage.any():
            return None
        leaf = np.array([recipe.MATERIALS[recipe.LEAF].colour for recipe in RECIPES])
        bloom = np.array([recipe.MATERIALS[recipe.RAY].colour for recipe in RECIPES])
        flower_fraction = self.flowering(sun_up) * (0.15, 0.19)
        colour = leaf + flower_fraction[:, None] * (bloom - leaf)
        field = np.column_stack((fractions @ colour, coverage)).reshape(*points.shape[:2], 4)
        field = gaussian_filter(field, (0.65, 0.65, 0), mode="constant")
        field[[0, -1], :] = 0
        field[:, [0, -1]] = 0
        return np.rint(field * 255).astype("u1"), transform

    def landscape(self, seed, sun_up):
        coarse = self.raster(seed, sun_up, LANDSCAPE_REACH_M, 12_000)
        if coarse is None:
            return None
        fine = self.raster(seed, sun_up, 128, 120_000)
        return LandscapeCover(
            *coarse, frozenset((*SURFACES, "distant terrain")),
            CoverDetail(*fine, (82, 115)) if fine is not None else None,
        )
