"""Damp sediment and leaf fragments on mapped mangrove floors."""

import numpy as np
import shapely

from outshine.materials.cypress_litter import deposit
from outshine.materials.edges import filtered_edge_weight
from outshine.materials.soil_palette import (
    MOJAVE_SURFACES,
    PATAGONIAN_SURFACES,
    SAVANNA_SURFACES,
    SONORAN_SURFACES,
)
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.vegetation.plant_sites import patch_density

MANGROVE_SEDIMENT = "mangrove sediment"
MANGROVE_DETAIL_SPAN_M = 1.94
MANGROVE_EDGE_M = 4.5
FLOOR_SOURCES = ("ground", "forest floor", "grass", "meadow", "wetland", "scrub", "sand")
REGIONAL_FLOOR_BASES = {
    surface
    for palette in (MOJAVE_SURFACES, PATAGONIAN_SURFACES, SAVANNA_SURFACES, SONORAN_SURFACES)
    for source, surface in palette.items()
    if source in FLOOR_SOURCES
}
MANGROVE_FLOOR_SURFACES = {
    name: f"{name} with mangrove sediment"
    for name in (*FLOOR_SOURCES, *sorted(REGIONAL_FLOOR_BASES))
}
MANGROVE_FLOOR_BLENDS = dict.fromkeys(MANGROVE_FLOOR_SURFACES.values(), MANGROVE_SEDIMENT)


class MangroveFloor:
    def __init__(self, footprint, source, seed):
        self.footprint = footprint
        self.source = source
        self.seed = seed
        self.clearance = indexed_boundary_distance(footprint.boundary)

    def sample(self, xy):
        inside = shapely.intersects_xy(self.footprint, *xy.T)
        distance = self.clearance(xy, MANGROVE_EDGE_M)
        signed = np.where(inside, 1, -1) * np.minimum(distance, MANGROVE_EDGE_M)
        coverage = filtered_edge_weight(signed, MANGROVE_EDGE_M, 0)
        active = coverage > 0
        deposition = patch_density(self.source, xy[active], self.seed, scale=1.65)
        coverage[active] *= 0.87 + 0.13 * deposition
        return coverage


def bake_mangrove_sediment(rng, fine, grain, hollows, drift):
    damp = np.clip(0.55 + 0.24 * hollows + 0.10 * grain, 0, 1)
    tint = 1.08 - 0.49 * damp + 0.15 * drift + 0.032 * fine
    roughness = 0.78 - 0.20 * damp + 0.026 * fine
    height = 0.00032 * fine + 0.0005 * grain + 0.0017 * hollows
    pitch = MANGROVE_DETAIL_SPAN_M / len(fine)
    for origin in rng.uniform(0, len(fine), (110, 2)):
        direction = rng.uniform(0, 2 * np.pi)
        length = rng.uniform(0.034, 0.124)
        deposit(
            tint, roughness, height, origin, (np.cos(direction), np.sin(direction)),
            length / pitch, length * rng.uniform(0.24, 0.46) / pitch,
            rng.uniform(0.9, 1.9), rng.uniform(0.0012, 0.0034),
        )
    macro = np.clip(0.45 + 0.22 * drift - 0.20 * damp, 0, 1)
    return tint, roughness, height, macro
