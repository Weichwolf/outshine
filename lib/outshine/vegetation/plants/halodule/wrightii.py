"""Halodule wrightii shoots with strap-like leaves."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._seagrass import seagrass_shoot

TAXON_ID = "outshine:taxon:wcvp:308065"
MATERIAL = "shoal grass"

MATERIALS = {
    MATERIAL: PlantMaterial((0.104, 0.203, 0.069), 0.72, transmission=0.37),
}


def shoot(rng):
    return seagrass_shoot(MATERIAL, rng, length=0.17, width=0.003, segments=4)
