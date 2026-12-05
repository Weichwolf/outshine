"""Root mapped upland heath and transfer the unresolved cover into the ground."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.substrates.soil.organic import ORGANIC
from outshine.vegetation.coastal_scrub import ScrubSites, scrub_planting_area
from outshine.vegetation.landscape_cover import (
    CoverDetail,
    LandscapeCover,
    geographic_cover_grid,
    smooth_ramp,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.gaylussacia import baccata
from outshine.vegetation.plants.vaccinium import angustifolium

APPALACHIAN_HEATH = "central-appalachian-blueberry-heath"
UPLAND_HEATH_RECIPES = {plant.TAXON_ID: plant for plant in (angustifolium, baccata)}
GEOMETRY_REACH_M = 88.0
HEATH_SUPPORT = frozenset((
    "ground", "regional soil", "grass", "meadow", "scrub", "forest floor",
    "regional wood", "distant terrain",
))


def mapped_upland_heath(atlas, source, reach):
    if atlas is None:
        return None
    origin = np.array((source.lon, source.lat))
    radius = reach / source.metres
    domain = shapely.box(*(origin - radius), *(origin + radius))
    areas = [area.intersection(domain) for profile, area in atlas.upland_heaths(domain)
             if profile == APPALACHIAN_HEATH]
    if not areas:
        return None
    area = shapely.transform(shapely.union_all(areas), lambda xy: source.metric(*xy.T))
    return area if area.area else None


@dataclass(frozen=True, slots=True)
class UplandHeath:
    source: object
    footprint: shapely.Geometry
    boundary: shapely.Geometry
    mapped_boundary: shapely.Geometry
    seed: int
    leaf_area: float

    @classmethod
    def fit(cls, source, area, seed, leaf_area, *, features, exclusion):
        footprint = scrub_planting_area(area, features, exclusion, clearance_m=0.63)
        if not footprint.area:
            return None
        shapely.prepare(footprint)
        return cls(source, footprint, footprint.boundary, area.boundary, seed, leaf_area)

    def field(self, xy):
        broad = patch_density(self.source, xy, self.seed ^ 0x480E, scale=1.95)
        pockets = patch_density(self.source, xy, self.seed ^ 0xC7A1, scale=0.43)
        texture = 0.67 * broad + 0.33 * pockets
        points = shapely.points(xy)
        habitat_edge = smooth_ramp(shapely.distance(points, self.mapped_boundary), 0, 6.5)
        contact_edge = smooth_ramp(shapely.distance(points, self.boundary), 0, 0.95)
        authority = habitat_edge * contact_edge * shapely.contains_xy(self.footprint, *xy.T)
        cover = 0.29 + 0.59 * smooth_ramp(texture, 0.24, 0.81)
        baccata_fraction = 0.17 + 0.38 * smooth_ramp(broad, 0.23, 0.85)
        return authority, cover, baccata_fraction, texture

    def grass_exclusion(self, xy):
        inside = shapely.contains_xy(self.footprint, *xy.T)
        if inside.any():
            authority, cover, _, _ = self.field(xy[inside])
            inside[inside] = authority * cover > 0.45
        return inside

    @staticmethod
    def geometry_share(distance):
        return 1 - smooth_ramp(distance, 28, GEOMETRY_REACH_M)

    def sites(self, eye, receipts, on_rock):
        window = self.footprint.intersection(shapely.Point(eye).buffer(GEOMETRY_REACH_M))
        if not window.area:
            return
        candidates = list(tile_sites(
            self.source, eye, GEOMETRY_REACH_M, self.seed ^ 0x3599, density=5.4,
            cell_size=2.4, receipts=receipts, footprint=window,
        ))
        if not candidates:
            return
        xy, marks = (np.concatenate(parts) for parts in zip(*candidates, strict=True))
        authority, cover, share, _ = self.field(xy)
        geometry = self.geometry_share(np.linalg.norm(xy - eye, axis=1))
        keep = (marks[:, 2] < authority * cover * geometry) & ~on_rock(xy)
        xy, marks, share = xy[keep], marks[keep], share[keep]
        huckleberry = np.mod(41 * marks[:, 1], 1) < share
        leaf_on = np.mod(87 * marks[:, 0], 1) < self.leaf_area
        scales = 0.77 + 0.34 * np.mod(31 * marks[:, 0], 1)
        for is_huckleberry, plant in enumerate(UPLAND_HEATH_RECIPES):
            for has_leaves in (False, True):
                select = (huckleberry == is_huckleberry) & (leaf_on == has_leaves)
                if select.any():
                    yield (plant, has_leaves), ScrubSites(
                        xy[select], marks[select], scales[select], self.footprint,
                    )

    def landscape(self, eye):
        origin = np.array([self.source.lon, self.source.lat])
        lower, upper = np.asarray(self.footprint.bounds).reshape(2, 2)
        leaf = np.array([plant.MATERIALS[plant.FOLIAGE].colour for plant in UPLAND_HEATH_RECIPES.values()])
        bark = np.array([plant.MATERIALS[plant.BARK].colour for plant in UPLAND_HEATH_RECIPES.values()])
        crown = bark + (leaf - bark) * self.leaf_area

        def raster(lo, hi, resolution):
            margin = 2 / resolution
            points, _, transform = geographic_cover_grid(
                self.source, origin + lo / self.source.metres - margin,
                origin + hi / self.source.metres + margin, resolution,
            )
            xy = points.reshape(-1, 2)
            active = shapely.contains_xy(self.footprint, *xy.T)
            xy = xy[active]
            authority, cover, huckleberry, texture = self.field(xy)
            crown_colour = crown[0] + (crown[1] - crown[0]) * huckleberry[:, None]
            ground = np.asarray(ORGANIC.reflectance) * (0.76 + 0.47 * texture[:, None])
            unresolved = cover * (1 - self.geometry_share(np.linalg.norm(xy - eye, axis=1)))
            colour = ground + (crown_colour - ground) * unresolved[:, None]
            pixels = np.zeros((len(active), 4), dtype=np.uint8)
            pixels[active] = np.rint(255 * np.column_stack((colour * authority[:, None], authority)))
            return pixels.reshape(*points.shape[:2], 4), transform

        regional = raster(lower, upper, 15_000)
        fine_lo, fine_hi = np.maximum(lower, eye - 147), np.minimum(upper, eye + 147)
        fine = CoverDetail(*raster(fine_lo, fine_hi, 77_000), (105, 139)) if np.all(fine_hi > fine_lo) else None
        return LandscapeCover(*regional, HEATH_SUPPORT, fine)
