"""World-anchored lava slabs, fractures and exposed crust on fitted terrain."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.natural_relief import TerrainRelief
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

SLAB_LAVA_RELIEF = TerrainRelief(
    27.0, 1.8, (), 0.78, 0.31, 0.88, 0.33, adaptive_levels=4,
    retain_coarse=True, coarse_error_m=0.072, coarse_levels=2,
)
SLAB_LAVA_SURFACES = {
    parent: f"{parent} with weathered lava crust"
    for parent in ("ground", "forest floor")
}
SLAB_LAVA_BASES = {mixed: parent for parent, mixed in SLAB_LAVA_SURFACES.items()}


def lava_layers(source, xy, seed):
    # Meter-scale slabs share the same lobe field as their surface exposure.
    shift = np.stack([
        patch_density(source, xy, seed ^ key, scale=1.24) - 0.5
        for key in (0x3D91, 0xAEF6)
    ], axis=1)
    warped = xy + 1.8 * shift
    lobe = 0.66 * patch_density(source, warped, seed ^ 0x1346, scale=0.57)
    lobe += 0.34 * patch_density(source, warped, seed ^ 0x41CE, scale=1.03)
    slabs = smoothstep(np.clip((lobe - 0.34) / 0.24, 0, 1))
    joint = smoothstep(np.clip(1 - np.abs(lobe - 0.415) / 0.065, 0, 1))
    width = patch_density(source, xy, seed ^ 0x7139, scale=0.43)
    fractures = joint * smoothstep(np.clip((width - 0.24) / 0.51, 0, 1))
    return slabs, fractures


def slab_lava_field(source, xy, grade, recipe, seed):
    slabs, fractures = lava_layers(source, xy, seed)
    chips = patch_density(source, xy, seed ^ 0xAA85, scale=0.15) - 0.5
    stable = 1 - smoothstep(np.clip((np.linalg.norm(grade, axis=1) - 1.1) / 1.5, 0, 1))
    return stable * (
        recipe.broad_m * (slabs - 0.46) - recipe.narrow_m * fractures + 0.14 * chips
    )


@dataclass(frozen=True, slots=True)
class SlabLavaExposure:
    footprint: object
    source: object
    seed: int

    def sample(self, xy):
        weights = np.zeros(len(xy), dtype="f4")
        inside = shapely.contains_xy(self.footprint, *xy.T)
        points = xy[inside]
        if len(points):
            slabs, fractures = lava_layers(self.source, points, self.seed)
            litter = patch_density(self.source, points, self.seed ^ 0xA671, scale=0.28)
            mask = 0.74 * slabs + 0.33 * fractures + 0.52 * litter
            edge = shapely.distance(shapely.points(points), self.footprint.boundary)
            fade = smoothstep(np.clip(edge / 1.2, 0, 1))
            weights[inside] = fade * smoothstep(np.clip((mask - 0.40) / 0.58, 0, 1))
        return weights
