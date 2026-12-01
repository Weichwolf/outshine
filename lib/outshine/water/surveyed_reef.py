"""Subsample relief for mapped reefs and conforming bed refinement."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.triangulation import split_edges
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

REEF_BED_MATERIAL = "submerged coastal reef"
REEF_STONE_MATERIAL = "coralline reef stone"
CARBONATE_REEF_BED = "submerged carbonate reef"
CARBONATE_REEF_STONE = "algae-covered carbonate reef stone"
LAGOON_BED = "submerged carbonate flat"
LAGOON_HARDGROUND = "biofilm over lagoon substrate"
REEF_BED_MATERIALS = (REEF_BED_MATERIAL, CARBONATE_REEF_BED, LAGOON_BED)
REEF_PALETTES = {"coralline": REEF_BED_MATERIAL, "carbonate": CARBONATE_REEF_BED}


@dataclass(frozen=True, slots=True)
class SurveyedReef:
    footprint: shapely.Geometry
    substrate: object
    relief_m: float
    bed_material: str = REEF_BED_MATERIAL

    @classmethod
    def from_recipe(cls, source, substrate, row, exclusion):
        relief = float(row["relief_m"])
        polygon = shapely.Polygon(row["lon_lat"])
        if not (0 < relief < np.inf and polygon.is_valid and polygon.area > 0):
            raise ValueError(
                "reef relief requires a valid footprint and positive height"
            )
        local = shapely.transform(
            polygon, lambda xy: (xy - [source.lon, source.lat]) * source.metres
        )
        palette = row.get("palette", "coralline")
        if palette not in REEF_PALETTES:
            raise ValueError(f"unknown surveyed reef palette: {palette}")
        return cls(
            local.difference(exclusion), substrate, relief, REEF_PALETTES[palette]
        )

    def refine(self, source, xy, faces):
        for _ in range(2):
            centre = xy[faces].mean(axis=1)
            rows = np.flatnonzero(shapely.contains_xy(self.footprint, *centre.T))
            active = rows[self.substrate.sample(source, centre[rows]) > 0.09]
            if len(active):
                xy, faces = split_edges(xy, faces, active)
        return xy, faces

    def relief(self, source, xy, survey, support, seed):
        height = np.zeros(len(xy))
        if self.footprint.is_empty:
            return height
        rows = np.flatnonzero(
            (support > 0) & shapely.contains_xy(self.footprint, *xy.T)
        )
        if not len(rows):
            return height
        rock = self.substrate.sample(source, xy[rows])
        rows = rows[rock > 0]
        rock = rock[rock > 0]
        distance = shapely.distance(shapely.points(xy[rows]), self.footprint.boundary)
        edge = smoothstep(np.clip(distance / 3.0, 0, 1))
        points = xy[rows]
        neighbours, weights = survey.soundings_around(source, points)
        field = fractured_rock(source, points, seed)
        coarse = fractured_rock(source, neighbours.reshape(-1, 2), seed)
        residual = field - (coarse.reshape(-1, 4) * weights).sum(axis=1)
        height[rows] = (
            self.relief_m * rock * edge * support[rows] * np.clip(residual, -1, 1)
        )
        return height


def fractured_rock(source, xy, seed):
    coarse = patch_density(source, xy, seed ^ 0x913C, scale=0.39)
    warp = xy + (coarse - 0.5)[:, None] * [0.82, -0.51]
    joint = patch_density(source, warp, seed ^ 0xA283, scale=0.29)
    chip = patch_density(source, warp, seed ^ 0x9919, scale=0.11)
    blocks = np.tanh((0.59 * coarse + 0.41 * joint - 0.5) * 4.6)
    seams = np.exp(-(((joint - 0.52) / 0.093) ** 2))
    return 0.84 * blocks - 0.39 * seams + 0.31 * (chip - 0.5)
