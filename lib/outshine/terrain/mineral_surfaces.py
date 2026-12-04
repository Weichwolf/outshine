"""Map evidenced mineral exposure onto the solved land surface."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.salt_crust import SALT_CRUST
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.substrates.bedrock.igneous.granite import (
    GLACIATED_GRANITE_SURFACE,
)
from outshine.terrain.substrates.sediment.gravel import GRANITIC_GRUS_SURFACE
from outshine.vegetation.plant_sites import patch_density

WEATHERED_GRANITE = "pale weathered granite"
MINERAL_PROFILES = {
    "salt-crust": (SALT_CRUST, 14.0),
    "weathered-granite": (WEATHERED_GRANITE, 8.0),
    "glaciated-granite": (GLACIATED_GRANITE_SURFACE, 1.3),
}
MINERAL_PARENTS = (
    "ground", "regional soil", "wetland", "sand", "bare rock", "scree", "scrub",
    "grass", "meadow", "forest floor", "regional wood",
)
MINERAL_SURFACES = {
    (base, target): f"{base} with {target}"
    for base in MINERAL_PARENTS
    for target, _ in MINERAL_PROFILES.values()
}
SALT_WORN_SURFACES = {
    mixed: f"worn {mixed}"
    for (_, target), mixed in MINERAL_SURFACES.items()
    if target == SALT_CRUST
}
SALT_ROAD_SURFACE = "unpaved road on salt crust"
MINERAL_BASES = {name: base for (base, _), name in MINERAL_SURFACES.items()}
MINERAL_BASES.update({worn: MINERAL_BASES[mixed] for mixed, worn in SALT_WORN_SURFACES.items()})
MINERAL_BASES[SALT_ROAD_SURFACE] = "unpaved road"
MINERAL_BLENDS = {name: target for (_, target), name in MINERAL_SURFACES.items()}
GRUS_BLENDS = frozenset(
    mixed for (base, target), mixed in MINERAL_SURFACES.items()
    if target == WEATHERED_GRANITE and base not in ("bare rock", "scree")
)
MINERAL_BLENDS.update(dict.fromkeys(GRUS_BLENDS, GRANITIC_GRUS_SURFACE))
MINERAL_BLENDS.update(dict.fromkeys((*SALT_WORN_SURFACES.values(), SALT_ROAD_SURFACE), SALT_CRUST))


@dataclass(frozen=True, slots=True)
class MineralExposure:
    exposure: PolygonExposure
    interior: shapely.Geometry
    material: str
    source: object
    seed: int

    @property
    def footprint(self):
        return self.exposure.footprint

    def sample(self, xy):
        inside = shapely.contains_xy(self.interior, *xy.T)
        weights = inside.astype("f4")
        weights[~inside] = self.exposure.sample(xy[~inside])
        if self.material == WEATHERED_GRANITE:
            selected = weights > 0
            if selected.any():
                exposed = patch_density(self.source, xy[selected], self.seed ^ 0xD7AC, scale=1.1)
                weights[selected] *= 0.40 + 0.60 * exposed
        return weights


def mapped_minerals(atlas, source, seed, reach):
    if atlas is None:
        return {}
    origin = np.array((source.lon, source.lat))
    radius = reach / source.metres
    extent = shapely.box(*(origin - radius), *(origin + radius))
    result = {}
    for profile, outline in atlas.mineral_surfaces(extent):
        material, feather = MINERAL_PROFILES[profile]
        footprint = shapely.transform(outline, lambda xy: source.metric(*xy.T))
        if footprint.area:
            shapely.prepare(footprint)
            exposure = PolygonExposure(footprint, footprint.boundary, feather)
            interior = footprint.buffer(-feather)
            shapely.prepare(interior)
            result[material] = MineralExposure(exposure, interior, material, source, seed)
    return result
