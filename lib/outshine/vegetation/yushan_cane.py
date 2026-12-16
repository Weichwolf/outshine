"""Yushan cane stands on Taiwan's open montane slopes and ridges."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.terrain.rock_support import rock_support
from outshine.vegetation.landscape_cover import (
    CoverDetail,
    LandscapeCover,
    raster_window,
    reserved_routes,
    smooth_ramp,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.yushania import niitakayamensis as cane
from outshine.vegetation.woodland_sites import spaced_sites

SOIL_SUPPORT = frozenset(("ground", "grass", "meadow", "scrub", "regional soil"))
TAIWAN_ECOREGION = 283  # Taiwan subtropical evergreen forests, WWF/RESOLVE atlas index.
REACH_M = 55
# Moderate clumps bracket the low end of the culm density reported at Tataka.
CANDIDATES_M2 = 35.0
SPACING_M = 0.155
SALT = 0x50E1


def geometry_share(distance):
    return 1 - smooth_ramp(distance, 14, REACH_M)


def unresolved_canopy(density, scale, share):
    disc = np.pi * SPACING_M**2
    stems = -np.expm1(-CANDIDATES_M2 * density * disc) / disc
    # Average the projected leaf area of the five species clumps.
    leaf_area = 0.064 * scale**2
    return -np.expm1(-stems * (1 - share) * leaf_area)


@dataclass
class CaneStand:
    cover: object
    surfaces: dict
    eye: np.ndarray
    seed: int

    @property
    def source(self):
        return self.cover.source

    @cached_property
    def support(self):
        return rock_support(
            self.surfaces,
            self.eye[:2],
            REACH_M + 4,
            self.cover.exclusion,
            materials=SOIL_SUPPORT,
        )

    def site_fields(self, xy):
        land, region = self.cover.land_cells(xy, include_wood=True)
        sites = np.flatnonzero((region == TAIWAN_ECOREGION) & np.isin(land, (20, 30)))
        if not len(sites):
            return sites, np.empty(0), np.empty(0)
        locations = xy[sites]
        longitudes, latitudes = self.cover.coordinates(locations)
        native = self.cover.atlas.native_mask(latitudes, longitudes, cane.TAXON_ID)
        height = self.source.covered_height(locations) + self.source.datum
        # Retain the lower and upper ecotones and leave unsupported cells to the base cover.
        belt = smooth_ramp(height, 2500, 2850) * (1 - smooth_ramp(height, 3260, 3580))
        active = native & np.isfinite(belt) & (belt > 0.015)
        sites, locations, height, belt = (
            sites[active],
            locations[active],
            height[active],
            belt[active],
        )
        broad = patch_density(self.source, locations, self.seed ^ SALT, scale=8.4)
        local = patch_density(self.source, locations, self.seed ^ 0x44B1, scale=1.9)
        density = belt * (0.085 + 0.87 * (0.67 * broad + 0.33 * local) ** 1.35)
        scale = (1.30 - 0.61 * smooth_ramp(height, 2840, 3430)) * (0.85 + 0.29 * local)
        return sites, density, scale

    def batches(self):
        if self.support is None:
            return
        height_at, domain = self.support
        chunks = list(
            tile_sites(
                self.source,
                self.eye[:2],
                REACH_M + 2,
                self.seed ^ SALT,
                density=CANDIDATES_M2,
                cell_size=2.5,
                footprint=domain,
            )
        )
        if not chunks:
            return
        xy, marks = (np.concatenate(rows) for rows in zip(*chunks, strict=True))
        sites, density, scale = self.site_fields(xy)
        selected = marks[sites, 2] < density
        xy, marks, scale = xy[sites[selected]], marks[sites[selected]], scale[selected]
        heights = height_at(xy)
        clearance = shapely.distance(domain.boundary, shapely.points(xy))
        eligible = np.flatnonzero(np.isfinite(heights) & (clearance > 0.42 * scale))
        kept = eligible[spaced_sites(xy[eligible], marks[eligible, 0], SPACING_M)]
        distance = np.linalg.norm(
            np.column_stack((xy[kept], heights[kept])) - self.eye, axis=1
        )
        live = np.mod(47 * marks[kept, 1], 1) < geometry_share(distance)
        kept, distance = kept[live], distance[live]
        variants = np.floor(5 * np.mod(13 * marks[kept, 0], 1)).astype(int)
        group = variants * 3 + np.digitize(distance, (20.0, 8.0))
        for key in np.unique(group):
            rows = kept[group == key]
            variant, detail = divmod(int(key), 3)
            yield (
                cane.PROFILE,
                int(key),
                cane.clump(variant, detail),
                np.column_stack(
                    (
                        xy[rows],
                        heights[rows] - 0.006,
                        2 * np.pi * marks[rows, 1],
                        scale[rows],
                    )
                ),
            )

    def landscape(self):
        coarse = self.raster(4100, 2 * CELLS_PER_DEGREE)
        if coarse is None:
            return None
        detail = self.raster(210, 105_000)
        return LandscapeCover(
            *coarse,
            SOIL_SUPPORT | {"distant terrain"},
            CoverDetail(*detail, (137, 185)) if detail is not None else None,
        )

    def raster(self, reach, resolution):
        grid = raster_window(
            self.cover, "worldcover", reach_m=reach, cells_per_degree=resolution
        )
        if grid is None:
            return None
        points, pitch, transform = grid
        xy = points.reshape(-1, 2)
        rows, density, scale = self.site_fields(xy)
        if not len(rows):
            return None
        bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
        routes = reserved_routes(self.source, xy[rows], pitch, bounds)
        rows, density, scale = rows[~routes], density[~routes], scale[~routes]
        share = np.zeros(len(rows))
        if self.support is not None:
            height_at, domain = self.support
            near = np.flatnonzero(
                np.linalg.norm(xy[rows] - self.eye[:2], axis=1) < REACH_M
            )
            samples = xy[rows[near]]
            roots = height_at(samples)
            clear = shapely.contains_xy(domain, *samples.T)
            distance = np.linalg.norm(
                np.column_stack((samples, roots)) - self.eye, axis=1
            )
            share[near] = np.where(clear, geometry_share(distance), 0.0)
        alpha = unresolved_canopy(density, scale, share)
        dapple = patch_density(self.source, xy[rows], self.seed ^ 0x5242, scale=1.15)
        green = np.asarray(cane.MATERIALS[cane.LEAVES].colour)
        dry = np.asarray(cane.MATERIALS[cane.CURED].colour)
        foliage = (0.68 + 0.27 * dapple[:, None]) * (0.87 * green + 0.13 * dry)
        pixels = np.zeros((len(xy), 4))
        pixels[rows, :3] = alpha[:, None] * foliage
        pixels[rows, 3] = alpha
        pixels = gaussian_filter(pixels.reshape(*points.shape[:2], 4), (0.70, 0.70, 0))
        pixels[[0, -1], :] = 0
        pixels[:, [0, -1]] = 0
        return np.rint(pixels * 255).astype(np.uint8), transform


def stand(cover, surfaces, eye, seed):
    if cover is None or cane.TAXON_ID not in cover.atlas.species.candidate_ids(
        ("TAI",)
    ):
        return None
    # The recipe describes Taiwan's exposed ridge form, not its wider range.
    _, region = cover.atlas.land_cells(
        np.array([cover.source.lat]), np.array([cover.source.lon])
    )
    if TAIWAN_ECOREGION in region:
        return CaneStand(cover, surfaces, eye, seed)
    return None
