"""Thalassia testudinum shoots with strap-like leaves."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._seagrass import seagrass_shoot

TAXON_ID = "outshine:taxon:wcvp:308879"
MATERIAL = "turtle grass"

MATERIALS = {
    MATERIAL: PlantMaterial((0.082, 0.17, 0.05), 0.66, transmission=0.33),
}


def shoot(rng):
    return seagrass_shoot(MATERIAL, rng, length=0.25, width=0.013, segments=6)
