"""Resolve mapped stand composition on the shared woodland anchors."""

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.sources.raster_elevation import RasterSamples
from outshine.terrain.volcanic import SLAB_LAVA_FORM, coherent_lava_footprint
from outshine.vegetation.coastal_conifer import vertical_height
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.plants.abies import kawakamii
from outshine.vegetation.plants.chamaecyparis import obtusa
from outshine.vegetation.plants.picea import abies, engelmannii, mariana
from outshine.vegetation.plants.pinus import banksiana, jeffreyi, sylvestris
from outshine.vegetation.plants.populus import tremuloides
from outshine.vegetation.plants.pseudotsuga import menziesii
from outshine.vegetation.plants.thuja import plicata
from outshine.vegetation.plants.tsuga import heterophylla, sieboldii
from outshine.vegetation.woodland_sites import (
    CANOPY_CANDIDATES_PER_M2,
    CANOPY_SCALE,
    MIN_STEM_SPACING_M,
    WOODLAND_SCALE_SAMPLES,
    DenseCanopy,
)

VRI_RECIPES = {"FDC": menziesii, "HW": heterophylla, "CW": plicata}
COASTAL_CONIFERS = {species.SPECIES: species for species in VRI_RECIPES.values()}
FUJI_CONIFERS = (obtusa, sieboldii)
SCANFI_RECIPES = {recipe.SPECIES: recipe for recipe in (banksiana, mariana)}
CONIFER_RECIPES = COASTAL_CONIFERS | {
    species.SPECIES: species for species in (*FUJI_CONIFERS, *SCANFI_RECIPES.values(), jeffreyi, engelmannii, kawakamii)
}
FUJI_LAVA_UNIT = "GSJ-Fuji-V03:Sd-Aog"
LANDFIRE_RECIPES = {7011: tremuloides, 7055: engelmannii, 7056: engelmannii}
DLR_RECIPES = {0: sylvestris, 1: abies}
DLR_FORMS = {code: recipe.SPECIES for code, recipe in DLR_RECIPES.items()} | {5: "beech", 6: "oak"}
STRUCTURE_HEIGHTS_M = {
    recipe.SPECIES: recipe.HEIGHTS_M[1]
    for recipe in (*DLR_RECIPES.values(), *SCANFI_RECIPES.values())
}
MONTANE_RECIPES = (tremuloides, engelmannii)
MONTANE_MIN_PIXELS = 3.5
MONTANE_FULL_PIXELS = 6.5
SPRUCE_SUPPLEMENTAL_CANDIDATES_M2 = 0.024
SCANFI_SUPPLEMENTAL_CANDIDATES_M2 = 0.046
SCANFI_SPACING_M = 1.8
SCANFI_CROWN_AREA_M2 = {banksiana.SPECIES: 4.77, mariana.SPECIES: 2.20}


class ForestStructure:
    """Sample dated stand height with a gradual return to the procedural prior."""

    def __init__(self, transform, height, cover):
        dx, u, west, v, dy, north = transform
        if u != 0 or v != 0 or dx <= 0 or dy >= 0 or height.shape != cover.shape:
            raise ValueError("forest structure requires a north-up geographic grid")
        self.transform = west, north, dx, dy
        observed = np.isfinite(cover) & (cover >= 0) & (cover <= 100)
        self.cover_valid = observed.astype(np.float32)
        self.cover_values = np.where(observed, cover * 0.01, 0).astype(np.float32, copy=False)
        self.support = np.where(
            np.isfinite(height) & np.isfinite(cover) & (height > 0),
            np.clip((cover - 12) / (28 - 12), 0, 1),
            0,
        )
        self.weighted_height = np.where(self.support > 0, height, 0) * self.support
        self.stocking_support = gaussian_filter(self.support, 2, mode="constant")
        weighted_cover = np.where(self.support > 0, cover * 0.01, 0) * self.support
        self.stocking_cover = gaussian_filter(weighted_cover, 2, mode="constant")

    @property
    def bounds(self):
        west, north, dx, dy = self.transform
        rows, cols = self.support.shape
        return west, north + rows * dy, west + cols * dx, north

    def pixels(self, lon, lat):
        west, north, dx, dy = self.transform
        row = (lat - north) / dy
        col = (lon - west) / dx
        return np.array((row.ravel(), col.ravel())), row.shape

    def feather(self, pixels):
        row, col = pixels
        rows, cols = self.weighted_height.shape
        edge = np.minimum(np.minimum(row, rows - row), np.minimum(col, cols - col))
        feather = np.clip(edge / 12, 0, 1)
        return feather**2 * (3 - 2 * feather)

    def scales(self, lon, lat, species, default):
        pixels, shape = self.pixels(lon, lat)
        support = RasterSamples.interpolate(self.support, pixels)
        heights = RasterSamples.interpolate(self.weighted_height, pixels)
        height = np.divide(heights, support, out=np.zeros_like(heights), where=support > 0)
        weight = (support * self.feather(pixels)).reshape(shape)
        rank = np.clip((default - CANOPY_SCALE[0]) / (CANOPY_SCALE[1] - CANOPY_SCALE[0]), 0, 1)
        # The survey describes canopy height at patch scale. Retain variation among adults.
        fitted = height.reshape(shape) * (0.76 + 0.34 * rank) / STRUCTURE_HEIGHTS_M[species]
        return default + weight * (fitted - default)

    def closure(self, lon, lat, default):
        pixels, shape = self.pixels(lon, lat)
        confidence = RasterSamples.interpolate(self.cover_valid, pixels)
        observed = RasterSamples.interpolate(self.cover_values, pixels)
        return default + (self.feather(pixels) * (observed - confidence * default)).reshape(shape)

    def spruce_recruitment(self, lon, lat):
        return self.recruitment_fraction(
            lon, lat, abies.SPECIES, abies.projected_crown_area(), MIN_STEM_SPACING_M,
            SPRUCE_SUPPLEMENTAL_CANDIDATES_M2,
        )

    def recruitment_fraction(self, lon, lat, species, crown_area, spacing, supplemental):
        pixels, _ = self.pixels(lon, lat)
        support = RasterSamples.interpolate(self.stocking_support, pixels)
        cover = RasterSamples.interpolate(self.stocking_cover, pixels)
        cover = np.divide(cover, support, out=np.zeros_like(cover), where=support > 0)
        sizes = self.scales(lon[:, None], lat[:, None], species, WOODLAND_SCALE_SAMPLES)
        area = crown_area * np.mean(sizes**2, axis=1)
        # Invert random crown overlap and the existing minimum-distance thinning.
        retained = -np.log1p(-np.clip(cover, 0, 0.95)) / area
        exclusion = np.pi * spacing**2
        limit = CANOPY_CANDIDATES_PER_M2 + supplemental
        union = np.minimum(exclusion * retained, -np.expm1(-exclusion * limit))
        candidates = -np.log1p(-union) / exclusion
        surplus = np.maximum(0, candidates - CANOPY_CANDIDATES_PER_M2)
        confidence = RasterSamples.interpolate(self.support, pixels) * self.feather(pixels)
        return np.clip(surplus * confidence / supplemental, 0, 1)


def inventoried_forms(species, marks):
    forms = np.ones(len(species), dtype=np.int8)
    # Use the fine part of the site mark so girth is independent of heading at
    # crown scale and remains available to the near and regional batches.
    rank = np.remainder(256 * marks[:, 1], 1.0)
    for recipe in FUJI_CONIFERS:
        inside = species == recipe.SPECIES
        thin, stout = recipe.GIRTH_QUANTILES
        forms[inside & (rank < thin)] = 2
        forms[inside & (rank >= stout)] = 3
    aspen = species == tremuloides.SPECIES
    forms[aspen] = (marks[aspen, 0] * 4).astype(int) % 2
    return forms


def stand_mix(record):
    if species := record.get("scanfi_species"):
        return np.array([species]), np.ones(1), np.ones(1)
    if (code := record.get("dlr_tree_species")) is not None:
        return np.array([DLR_FORMS[code]]), np.ones(1), np.ones(1)
    if (recipe := LANDFIRE_RECIPES.get(record.get("landfire_evt"))) is not None:
        return np.array([recipe.SPECIES]), np.ones(1), np.ones(1)
    if record.get("taiwan_formation") == 1:
        return np.array([kawakamii.SPECIES]), np.ones(1), np.ones(1)
    rows = record["species"]
    names, weights, scales = [], [], []
    height = record["leading_height_m"]
    stems = record["live_stems_ha"]
    area = record["basal_area_m2_ha"]
    average_dbh = np.sqrt(4 * area / (np.pi * stems)) if area and stems else 0.55
    for index, (code, share) in enumerate(rows):
        recipe = VRI_RECIPES.get(code)
        target = height if index == 0 else record["second_height_m"] or 0.87 * height
        if recipe is None:
            names.append("")
            scales.append(1.0)
            dbh = average_dbh
        else:
            names.append(recipe.SPECIES)
            ratio = target / vertical_height(recipe.plan(1))
            scales.append(ratio)
            dbh = recipe.DBH_M * ratio
        # The photo inventory reports basal-area shares. Sample stems by
        # dividing each share by its representative stem cross-section.
        weights.append(share / dbh**2)
    cumulative = np.cumsum(weights) / np.sum(weights)
    cumulative[-1] = 1.0
    return np.array(names), cumulative, np.array(scales)


class ForestInventory:
    def __init__(self, records, source, *, fuji_lava=None, utc=None, structure=None):
        self.source = source
        self.fuji_lava = fuji_lava
        self.utc = utc
        self.structure = structure
        self.dense_canopy = (
            DenseCanopy(fuji_lava, additional_candidates_m2=0.073, spacing_m=2.13)
            if fuji_lava is not None else None
        )
        origin = np.array([source.lon, source.lat])
        self.footprints = np.array([
            shapely.transform(footprint, lambda xy: (xy - origin) * source.metres)
            for _, footprint in records
        ], dtype=object)
        # Index disconnected patches separately. One inventory class can span an entire region.
        parts, self.footprint_rows = shapely.get_parts(self.footprints, return_index=True)
        self.footprint_index = shapely.STRtree(parts)
        self.mixes = tuple(stand_mix(record) for record, _ in records)
        self.dominant_only = tuple(
            "dlr_tree_species" in record or "scanfi_species" in record
            or record.get("taiwan_formation") == 1
            for record, _ in records
        )
        self.observed_woodland = tuple(
            footprint for (record, _), footprint in zip(records, self.footprints, strict=True)
            if "species" in record or "scanfi_species" in record
        )
        conifers = np.array([
            sum(share for code, share in record.get("species", ()) if code in VRI_RECIPES) >= 70
            for record, _ in records
        ], dtype=bool)
        self.conifer_floor = shapely.union_all(self.footprints[conifers])
        self.montane = {}
        for recipe in MONTANE_RECIPES:
            indices = [
                index for index, (record, _) in enumerate(records)
                if LANDFIRE_RECIPES.get(record.get("landfire_evt")) is recipe
            ]
            if indices:
                self.montane[recipe.SPECIES] = shapely.union_all(self.footprints[indices])
        if self.dense_canopy is None and (aspen := self.montane.get(tremuloides.SPECIES)) is not None:
            self.dense_canopy = DenseCanopy(aspen, additional_candidates_m2=0.032, spacing_m=2.75)
        if self.dense_canopy is None and (
            fir := shapely.union_all([
                footprint for species, footprint in self.dominant_woodland
                if species == kawakamii.SPECIES
            ])
        ).area > 0:
            # A closed subalpine stand needs more stems than the generic woodland prior.
            self.dense_canopy = DenseCanopy(fir, additional_candidates_m2=0.029, spacing_m=2.75)
        self.scanfi_domains = tuple(
            (record["scanfi_species"], footprint)
            for (record, _), footprint in zip(records, self.footprints, strict=True)
            if "scanfi_species" in record
        )
        if self.dense_canopy is None and self.structure is not None and self.scanfi_domains:
            for _, footprint in self.scanfi_domains:
                shapely.prepare(footprint)
            domain = shapely.union_all([footprint for _, footprint in self.scanfi_domains])
            self.dense_canopy = DenseCanopy(
                domain, SCANFI_SUPPLEMENTAL_CANDIDATES_M2, SCANFI_SPACING_M,
                self.scanfi_recruitment,
            )
        if self.dense_canopy is None and self.structure is not None:
            survey = shapely.transform(shapely.box(*structure.bounds), lambda xy: (xy - origin) * source.metres)
            spruce = shapely.union_all([
                footprint for species, footprint in self.dominant_woodland if species == abies.SPECIES
            ]).intersection(survey)
            if not spruce.is_empty:
                self.dense_canopy = DenseCanopy(
                    spruce, SPRUCE_SUPPLEMENTAL_CANDIDATES_M2, MIN_STEM_SPACING_M,
                    self.spruce_recruitment,
                )

    def spruce_recruitment(self, xy):
        lon, lat = (xy / self.source.metres + [self.source.lon, self.source.lat]).T
        return self.structure.spruce_recruitment(lon, lat)

    def scanfi_recruitment(self, xy):
        fractions = np.zeros(len(xy))
        for species, footprint in self.scanfi_domains:
            selected = shapely.intersects_xy(footprint, *xy.T)
            lon, lat = (xy[selected] / self.source.metres + [self.source.lon, self.source.lat]).T
            fractions[selected] = self.structure.recruitment_fraction(
                lon, lat, species, SCANFI_CROWN_AREA_M2[species], SCANFI_SPACING_M,
                SCANFI_SUPPLEMENTAL_CANDIDATES_M2,
            )
        return fractions

    @property
    def dominant_woodland(self):
        return tuple(
            (names[0], footprint)
            for (names, _, _), footprint, dominant in zip(
                self.mixes, self.footprints, self.dominant_only, strict=True,
            )
            if dominant
        )

    @classmethod
    def from_atlas(cls, atlas, source, reach, *, utc=None):
        if atlas is None:
            return None
        delta = reach / source.metres
        origin = np.array([source.lon, source.lat])
        extent = shapely.box(*(origin - delta), *(origin + delta))
        records = []
        for record, footprint in atlas.forest_stands(extent):
            if (code := record.get("dlr_tree_species")) is not None:
                if code not in DLR_FORMS:
                    continue
                recipe = DLR_RECIPES.get(code)
            elif (species := record.get("scanfi_species")) is not None:
                recipe = SCANFI_RECIPES.get(species)
                if recipe is None or utc is None or utc.year not in record["camera_years"]:
                    continue
            elif record.get("taiwan_formation") == 1:
                recipe = kawakamii
                if recipe.TAXON_ID not in atlas.species.candidate_ids(("TAI",)):
                    continue
            else:
                recipe = LANDFIRE_RECIPES.get(record.get("landfire_evt"))
            if recipe is None or recipe.TAXON_ID in atlas.species.records:
                records.append((record, footprint))
        fuji_lava = None
        if (
            FUJI_LAVA_UNIT in atlas.geology_indices
            and {recipe.TAXON_ID for recipe in FUJI_CONIFERS}.issubset(
                atlas.species.candidate_ids(("JAP",))
            )
        ):
            footprint = coherent_lava_footprint(
                atlas, source, reach, form=SLAB_LAVA_FORM, unit=FUJI_LAVA_UNIT,
            )
            if not footprint.is_empty:
                fuji_lava = footprint
        structure = None
        if (
            utc is not None
            and any(
                record.get("dlr_tree_species") in DLR_RECIPES or "scanfi_species" in record
                for record, _ in records
            )
            and (window := atlas.forest_structure(extent, utc.year)) is not None
        ):
            structure = ForestStructure(*window)
        return (
            cls(records, source, fuji_lava=fuji_lava, utc=utc, structure=structure)
            if records or fuji_lava is not None else None
        )

    def aspen_season(self, xy):
        if self.utc is None:
            return np.zeros(len(xy), dtype=np.int8)
        source = self.source
        latitude = source.lat + xy[:, 1] / source.metres[1]
        cohort = patch_density(source, xy, 0xDB5AA, scale=31.0)
        return tremuloides.season(self.utc.timetuple().tm_yday, latitude, cohort)

    def classify(self, xy, marks, canopy):
        species = np.full(len(xy), "", dtype="<U24")
        scale = marks[:, 2].copy()
        positions, patches = self.footprint_index.query(
            shapely.points(xy), predicate="covered_by"
        )
        polygons = self.footprint_rows[patches]
        claimed = np.zeros(len(xy), dtype=bool)
        mature = np.broadcast_to(canopy, len(xy))
        for polygon in np.unique(polygons):
            selected = positions[polygons == polygon]
            selected = selected[~claimed[selected]]
            claimed[selected] = True
            names, cumulative, multipliers = self.mixes[polygon]
            choices = np.searchsorted(cumulative, marks[selected, 0], side="right")
            species[selected] = names[choices]
            if self.dominant_only[polygon]:
                if names[0] == kawakamii.SPECIES:
                    adult = selected[mature[selected]]
                    scale[adult] = np.interp(scale[adult], CANOPY_SCALE, kawakamii.ADULT_SCALE)
                elif self.structure is not None and names[0] in STRUCTURE_HEIGHTS_M:
                    adult = selected[mature[selected]]
                    lon, lat = (xy[adult] / self.source.metres + [self.source.lon, self.source.lat]).T
                    scale[adult] = self.structure.scales(lon, lat, names[0], scale[adult])
                continue
            if names[0] in self.montane:
                is_aspen = names[0] == tremuloides.SPECIES
                adult, young = selected[mature[selected]], selected[~mature[selected]]
                scale[adult] = np.interp(scale[adult], CANOPY_SCALE, (0.78, 1.18))
                if is_aspen:
                    scale[young] *= 0.45
                continue
            field = (names[choices] != "") & mature[selected]
            selected, choices = selected[field], choices[field]
            lower, upper = CANOPY_SCALE
            variation = (scale[selected] - lower) / (upper - lower)
            scale[selected] = multipliers[choices] * (0.86 + 0.28 * variation)
        if self.fuji_lava is not None:
            # The belt transects support a mosaic of hinoki and hemlock stands.
            # Keep a mixed complement in the inferred stand on the mapped flow.
            rows = np.flatnonzero(~claimed & shapely.contains_xy(self.fuji_lava, *xy.T))
            patch = patch_density(self.source, xy[rows], 0x50F1, scale=9.0)
            rank = marks[rows, 0]
            hinoki = rank < 0.87 * (0.23 + 0.68 * patch)
            hemlock = (rank < 0.87) & ~hinoki
            for recipe, mask in zip(FUJI_CONIFERS, (hinoki, hemlock), strict=True):
                selected = rows[mask]
                species[selected] = recipe.SPECIES
                adult = selected[mature[selected]]
                if len(adult):
                    target = np.interp(scale[adult], CANOPY_SCALE, recipe.CANOPY_RANGE_M)
                    scale[adult] = target / vertical_height(recipe.plan(1))
        return species, scale
