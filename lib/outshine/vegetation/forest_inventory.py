"""Resolve mapped stand composition on the shared woodland anchors."""

import numpy as np
import shapely

from outshine.vegetation.coastal_conifer import vertical_height
from outshine.vegetation.plants.pseudotsuga import menziesii
from outshine.vegetation.plants.thuja import plicata
from outshine.vegetation.plants.tsuga import heterophylla
from outshine.vegetation.woodland_sites import CANOPY_SCALE

VRI_RECIPES = {"FDC": menziesii, "HW": heterophylla, "CW": plicata}
COASTAL_CONIFERS = {species.SPECIES: species for species in VRI_RECIPES.values()}


def stand_mix(record):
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
    def __init__(self, records, source):
        origin = np.array([source.lon, source.lat])
        self.footprints = shapely.STRtree(
            [
                shapely.transform(footprint, lambda xy: (xy - origin) * source.metres)
                for _, footprint in records
            ]
        )
        self.mixes = tuple(stand_mix(record) for record, _ in records)
        conifers = np.array([
            sum(share for code, share in record["species"] if code in VRI_RECIPES) >= 70
            for record, _ in records
        ], dtype=bool)
        self.conifer_floor = shapely.union_all(self.footprints.geometries[conifers])

    @classmethod
    def from_atlas(cls, atlas, source, reach):
        if atlas is None:
            return None
        delta = reach / source.metres
        origin = np.array([source.lon, source.lat])
        extent = shapely.box(*(origin - delta), *(origin + delta))
        records = tuple(atlas.forest_stands(extent))
        return cls(records, source) if records else None

    def classify(self, xy, marks, canopy):
        species = np.full(len(xy), "", dtype="<U24")
        scale = marks[:, 2].copy()
        positions, polygons = self.footprints.query(
            shapely.points(xy), predicate="covered_by"
        )
        claimed = np.zeros(len(xy), dtype=bool)
        mature = np.broadcast_to(canopy, len(xy))
        for polygon in np.unique(polygons):
            selected = positions[polygons == polygon]
            selected = selected[~claimed[selected]]
            claimed[selected] = True
            names, cumulative, multipliers = self.mixes[polygon]
            choices = np.searchsorted(cumulative, marks[selected, 0], side="right")
            species[selected] = names[choices]
            field = (names[choices] != "") & mature[selected]
            selected, choices = selected[field], choices[field]
            lower, upper = CANOPY_SCALE
            variation = (scale[selected] - lower) / (upper - lower)
            scale[selected] = multipliers[choices] * (0.86 + 0.28 * variation)
        return species, scale
