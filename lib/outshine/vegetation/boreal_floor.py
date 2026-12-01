"""Resolve boreal moss and native dwarf shrubs on finished woodland ground."""

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.terrain.rock_support import rock_support
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.vaccinium import myrtillus, vitis_idaea

FIELD_REACH_M = 38.0
FIELD_FULL_REACH_M = 27.0
SHRUBS = (myrtillus, vitis_idaea)


class BorealFloor:
    def __init__(self, cover, domain, stems, seed):
        self.cover = cover
        self.domain = domain
        self.stems = cKDTree(stems)
        self.seed = seed
        shapely.prepare(domain)

    def moisture(self, xy):
        """Use local crown shelter and unresolved metre-scale microhabitat."""
        distance, _ = self.stems.query(xy, k=3, distance_upper_bound=8.0)
        contribution = 0.85 * np.exp(-0.5 * (distance / 2.45)**2)
        shade = 1 - np.prod(1 - contribution, axis=1)
        pockets = patch_density(self.cover.source, xy, self.seed ^ 0xB699, scale=0.73)
        return 0.16 + 0.49 * shade + 0.35 * pockets

    def native_range(self, xy):
        inside = shapely.contains_xy(self.domain, *xy.T)
        native = np.zeros((len(SHRUBS), len(xy)), dtype=bool)
        if inside.any():
            lon, lat = self.cover.coordinates(xy[inside])
            for row, species in zip(native, SHRUBS, strict=True):
                row[inside] = self.cover.atlas.native_mask(lat, lon, species.TAXON_ID)
        return native

    def replaces_understory(self, xy):
        return self.native_range(xy).any(axis=0)

    def moss_suitability(self, xy, fallback):
        supported = shapely.contains_xy(self.domain, *xy.T)
        suitability = fallback(xy)
        suitability[supported] = 0.22 + 0.76 * self.moisture(xy[supported])
        return suitability

    def moss_radius_scale(self, xy):
        supported = shapely.contains_xy(self.domain, *xy.T)
        scale = np.ones(len(xy))
        scale[supported] += 0.88 * self.moisture(xy[supported])
        return scale

    def moss_blend(self, vertices):
        xy = np.asarray(vertices)[:, :2]
        supported = shapely.contains_xy(self.domain, *xy.T)
        weight = np.zeros(len(xy), dtype="f4")
        if supported.any():
            points = xy[supported]
            setback = shapely.distance(shapely.points(points), self.domain.boundary)
            moisture = self.moisture(points)
            weight[supported] = (
                0.86 * smooth_ramp(moisture, 0.41, 0.75) * smooth_ramp(setback, 0.04, 0.90)
            )
        return weight

    def shrub_sites(self, surfaces, centre, exclusion, *, snow_depth_m=0.0):
        reach = FIELD_REACH_M
        if snow_depth_m >= 0.28:
            return
        support = rock_support(
            surfaces, centre, reach + 0.75, exclusion, materials=("forest floor",),
        )
        if support is None:
            return
        height_at, soil = support
        domain = soil.intersection(self.domain)
        if domain.is_empty:
            return
        source = self.cover.source
        chunks = list(tile_sites(
            source, centre, reach, self.seed ^ 0x9FB1, density=6.3, cell_size=3,
            footprint=domain,
        ))
        if not chunks:
            return
        xy, marks = (np.concatenate(parts) for parts in zip(*chunks, strict=True))
        inside = shapely.contains_xy(domain, *xy.T)
        xy, marks = xy[inside], marks[inside]
        moisture = self.moisture(xy)
        distance = np.linalg.norm(xy - centre, axis=1)
        scale = 0.72 + 0.50 * marks[:, 1]
        setback = shapely.distance(shapely.points(xy), domain.boundary)
        fade = 1 - smooth_ramp(distance, FIELD_FULL_REACH_M, reach)
        recovery = 0.43 + 0.57 * smooth_ramp(setback, 0.31, 1.6)
        presence = np.clip(1.52 * moisture - 0.33, 0.0, 0.88) * fade * recovery
        visible = (marks[:, 2] < presence) & (setback > 0.43 * scale)
        xy, marks, moisture, distance, scale = (
            values[visible] for values in (xy, marks, moisture, distance, scale)
        )
        native = self.native_range(xy)
        prefer_bilberry = marks[:, 0] < 0.14 + 0.95 * moisture
        bilberry = native[0] & (~native[1] | prefer_bilberry)
        lingonberry = native[1] & ~bilberry
        height = height_at(xy)
        anchors = np.c_[xy, height - 0.017]
        rotation = 2 * np.pi * np.mod(19 * marks[:, 0], 1)
        form = marks[:, 1] > 0.53
        finite = np.isfinite(height)
        for species, selected, height_m in zip(
            SHRUBS, (bilberry, lingonberry), (0.26, 0.17), strict=True,
        ):
            selected &= finite & (height_m * scale > snow_depth_m)
            if species is myrtillus and self.cover.month not in range(5, 11):
                continue
            for variant in (False, True):
                for detailed in (False, True):
                    keep = selected & (form == variant) & ((distance < 15) == detailed)
                    if keep.any():
                        yield species, variant, detailed, anchors[keep], rotation[keep], scale[keep]

    def shrub_batches(self, surfaces, centre, exclusion, *, snow_depth_m=0.0):
        for recipe, variant, detail, anchor, angle, scale in self.shrub_sites(
            surfaces, centre, exclusion, snow_depth_m=snow_depth_m,
        ):
            yield recipe.MATERIAL, *scatter_mesh(
                recipe.geometry(variant, detail), anchor, angle, scale,
            )
