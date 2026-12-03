"""Low coastal heath on the fitted mainland clifftop."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely

from outshine.geometry.polygons import polygons
from outshine.vegetation.coastal_scrub import (
    ScrubSites,
    scrub_planting_area,
)
from outshine.vegetation.fractional_cover import sample_cover_fractions
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.frankenia import pauciflora
from outshine.vegetation.plants.scaevola import crassifolia
from outshine.vegetation.plants.westringia import dampieri
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.water.shore_grade import smoothstep

WA_CLIFF_HEATH = "wa-dpird-zuytdorp-coastal-heath"
HEATH_REACH_M = 340.0
HEATH_MAX_INLAND_M = 320.0
HEATH_FORMS = {
    dampieri.TAXON_ID: (dampieri, dampieri.coastal_rosemary),
    pauciflora.TAXON_ID: (pauciflora, pauciflora.sea_heath),
    crassifolia.TAXON_ID: (crassifolia, crassifolia.thickleaf_fanflower),
}


def mainland_heath(mapped, water_plan):
    """Limit the broad polygon with the fitted shoreline and exclude sea stacks."""
    if mapped.is_empty:
        return shapely.Polygon(), shapely.LineString()
    ocean = shapely.union_all([b.footprint for b in water_plan if b.water_class == "ocean"])
    if ocean.is_empty:
        return shapely.Polygon(), shapely.LineString()
    extent = shapely.box(*mapped.bounds).buffer(HEATH_MAX_INLAND_M + 20, quad_segs=2)
    coast = ocean.intersection(extent)
    islands = shapely.union_all([
        shapely.Polygon(ring) for area in polygons(coast) for ring in area.interiors
    ])
    shore = ocean.boundary.intersection(extent).difference(islands.boundary)
    mainland = mapped.difference(shapely.union_all((coast, islands)))
    return mainland.intersection(shore.buffer(HEATH_MAX_INLAND_M, quad_segs=3)), shore


def ramp(values, start, stop):
    return smoothstep(np.clip((values - start) / (stop - start), 0, 1))


@dataclass(frozen=True, slots=True)
class CliffHeath:
    source: object
    footprint: shapely.Geometry
    shore: shapely.Geometry
    seed: int
    fractions: tuple
    dem: object

    @classmethod
    def from_scene(cls, source, footprint, shore, seed, *, features, exclusion, fractions, dem):
        if footprint.is_empty:
            return None
        planted = scrub_planting_area(footprint, features, exclusion, clearance_m=0.76)
        return cls(source, planted, shore, seed, fractions, dem) if planted.area else None

    def field(self, xy):
        points = shapely.points(xy)
        inland = shapely.distance(points, self.shore)
        # Seed the open patches on skeletal soils before mixing the species.
        broad = patch_density(self.source, xy, self.seed ^ 0x6DE2, scale=2.4)
        small = patch_density(self.source, xy, self.seed ^ 0x58B1, scale=0.56)
        patches = 0.60 * broad + 0.40 * small
        cover = 0.14 + 0.58 * ramp(patches, 0.24, 0.75)
        if self.fractions:
            green, bare, weight = sample_cover_fractions(self.source, xy, self.fractions)
            observed = np.clip(green + 0.23 * np.maximum(0, 1 - green - bare), 0.07, 0.78)
            cover = (1 - 0.73 * weight) * cover + (0.73 * weight) * observed
            cover *= 0.73 + 0.43 * patches
        crest = ramp(inland, 5, 23) * (1 - ramp(inland, 160, HEATH_MAX_INLAND_M))
        clear = ramp(shapely.distance(points, self.footprint.boundary), 0, 1.6)
        rock = self.ground_weight(xy)
        cover = cover * crest * clear * rock
        # Sea heath occupies the more exposed lower pockets.
        seaward = 1 - ramp(inland, 25, 135)
        low = np.clip(0.23 + 0.36 * seaward + 0.12 * (small - 0.5), 0, 1)
        broadleaf = 0.23 + 0.16 * broad * (1 - 0.45 * seaward)
        mix = np.column_stack((1 - low - broadleaf, low, broadleaf))
        return cover, mix

    def ground_weight(self, xy):
        coordinates = (
            (xy[:, None] + [[0, 0], [-4, 0], [4, 0], [0, -4], [0, 4]]) / self.source.metres
            + [self.source.lon, self.source.lat]
        )
        lon, lat = np.moveaxis(coordinates, -1, 0)
        heights, _ = self.dem.sample_with_zoom(lat, lon, allow_missing=True)
        base, left, right, down, up = heights.T
        grade = np.hypot(right - left, up - down) / 8
        eligible = ramp(base, 11, 24) * (1 - ramp(grade, 0.55, 0.94))
        return np.nan_to_num(eligible)

    def sites(self, eye, receipts):
        window = self.footprint.intersection(shapely.Point(eye).buffer(HEATH_REACH_M + 3))
        if not window.area:
            return ()
        stamps = list(tile_sites(
            self.source, eye, HEATH_REACH_M + 3, self.seed ^ 0x9BF7,
            density=2.4, cell_size=5, receipts=receipts, footprint=window,
        ))
        if not stamps:
            return ()
        xy, marks = (np.concatenate(parts) for parts in zip(*stamps, strict=True))
        cover, mix = self.field(xy)
        distance = np.linalg.norm(xy - eye, axis=1)
        keep = marks[:, 2] < 1.65 * cover * (1 - ramp(distance, 105, HEATH_REACH_M))
        xy, marks, mix = xy[keep], marks[keep], mix[keep]
        stable = spaced_sites(xy, marks[:, 0], 0.49)
        xy, marks, mix = xy[stable], marks[stable], mix[stable]
        # Independent ranks avoid correlating plant size with the species draw.
        rank = np.mod(59 * marks[:, 1], 1)
        owner = (rank[:, None] > np.cumsum(mix[:, :-1], axis=1)).sum(axis=1)
        scale = 0.73 + 0.55 * np.mod(31 * marks[:, 0], 1)
        return tuple(
            (species, ScrubSites(xy[owner == i], marks[owner == i], scale[owner == i], self.footprint))
            for i, species in enumerate(HEATH_FORMS)
            if (owner == i).any()
        )


@cache
def heath_geometry(species, group):
    lod, form = divmod(group, 4)
    plant, detailed_mesh = HEATH_FORMS[species]
    meshes = detailed_mesh(form, lod)
    if lod:
        return meshes
    return {plant.FOLIAGE: meshes[plant.FOLIAGE]}
