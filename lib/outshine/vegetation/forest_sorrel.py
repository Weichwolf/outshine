"""Use the same redwood sorrel colony field for rooted shoots and distant cover."""

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree

from outshine.materials.needle_litter import NEEDLE_FLOOR
from outshine.vegetation.landscape_cover import (
    CoverDetail,
    LandscapeCover,
    raster_window,
    smooth_ramp,
)
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.oxalis import oregana

SORREL = ObservedPlant(
    oregana.TAXON_ID,
    oregana.PROFILE,
    frozenset(),
    oregana.geometry,
    reach=27,
    spacing=0.117,
    candidates_m2=43,
    patch_m=1.55,
    fine_reach=6,
    salt=0xA311,
    scale=(0.70, 1.24),
    burial_m=0.008,
)


class ForestSorrel:
    def __init__(self, cover, domain, woodland_evidence, stems, seed, snow_depth_m, *, floor_weight=None):
        self.cover = cover
        self.domain = domain
        self.woodland_evidence = woodland_evidence
        self.stems = cKDTree(stems)
        self.seed = seed
        self.floor_weight = floor_weight
        self.exposure = 1 - smooth_ramp(snow_depth_m, 0.043, 0.145)
        shapely.prepare(domain)
        self.edge = domain.boundary
        shapely.prepare(self.edge)

    def fraction(self, xy):
        """Combine inferred clonal patches with shelter and mapped forest evidence."""
        inside = shapely.contains_xy(self.domain, *xy.T)
        candidates = xy[inside]
        native = np.zeros(len(xy), dtype=bool)
        if len(candidates):
            lon, lat = self.cover.coordinates(candidates)
            native[inside] = self.woodland_evidence(
                candidates
            ) & self.cover.atlas.native_mask(
                lat,
                lon,
                oregana.TAXON_ID,
            )
        weight = np.zeros(len(xy))
        if not native.any():
            return weight
        supported = xy[native]
        tree_distance, _ = self.stems.query(supported, k=3, distance_upper_bound=24)
        crowns = 0.81 * np.exp(-0.5 * (tree_distance / 6.3) ** 2)
        shade = 1 - np.prod(1 - crowns, axis=1)
        points = shapely.points(supported)
        near_edge = shapely.dwithin(self.edge, points, 7.0)
        edge = np.full(len(supported), 7.0)
        edge[near_edge] = shapely.distance(self.edge, points[near_edge])
        shelter = (0.42 + 0.58 * shade) * (0.53 + 0.47 * smooth_ramp(edge, 0.15, 7.0))
        colony = patch_density(
            self.cover.source, supported, self.seed ^ 0x2E67, scale=SORREL.patch_m
        )
        gaps = patch_density(
            self.cover.source, supported, self.seed ^ 0xA872, scale=0.29
        )
        carpet = smooth_ramp(0.73 * colony + 0.27 * gaps, 0.25, 0.71)
        if self.floor_weight is not None:
            carpet *= self.floor_weight(supported)
        weight[native] = self.exposure * shelter * carpet
        return weight

    def batches(self, surfaces, eye_xy, planting):
        plant = SORREL
        halo = plant.reach + plant.spacing
        sites = list(
            tile_sites(
                self.cover.source,
                eye_xy,
                halo,
                self.seed ^ plant.salt,
                density=plant.candidates_m2,
                cell_size=3,
                footprint=planting,
            )
        )
        if not sites:
            return
        xy, marks = (np.concatenate(columns) for columns in zip(*sites, strict=True))
        distance = np.linalg.norm(xy - eye_xy, axis=1)
        fade = 1 - smooth_ramp(distance, 19, plant.reach)
        keep = marks[:, 2] < self.fraction(xy) * fade
        yield from rooted_woody_batches(
            self.cover,
            plant,
            surfaces,
            eye_xy,
            halo,
            xy[keep],
            marks[keep],
            habitat=planting,
            minimum_fit=0.76,
            materials=("forest floor",),
        )

    def raster(self, reach, resolution):
        window = raster_window(
            self.cover, "worldcover", reach_m=reach, cells_per_degree=resolution
        )
        if window is None:
            return None
        grid, _, transform = window
        if min(grid.shape[:2]) < 3:
            return None
        xy = grid.reshape(-1, 2)
        fraction = self.fraction(xy)
        if not fraction.any():
            return None
        density = 0.84 * fraction**1.34
        tone = patch_density(self.cover.source, xy, self.seed ^ 0xA1E3, scale=0.14)
        leaf, shade = (
            np.asarray(oregana.MATERIALS[name].colour)
            for name in (oregana.LEAF, oregana.SHADE_LEAF)
        )
        colour = 0.81 * (shade + (leaf - shade) * tone[:, None])
        rgbs = np.column_stack((colour * density[:, None], density))
        pixels = gaussian_filter(
            rgbs.reshape(*grid.shape[:2], 4), (0.52, 0.52, 0), mode="constant"
        )
        pixels[[0, -1], :] = 0
        pixels[:, [0, -1]] = 0
        return np.rint(255 * pixels).astype(np.uint8), transform

    def landscape(self):
        coarse = self.raster(190, 42_000)
        if coarse is None:
            return None
        fine = self.raster(63, 172_000)
        detail = CoverDetail(*fine, (39, 56)) if fine is not None else None
        return LandscapeCover(
            *coarse, frozenset(("forest floor", NEEDLE_FLOOR, "regional wood")), detail
        )
