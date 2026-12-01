"""Growth form of Ambrosia deltoidea."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._xeric_shrub import xeric_shrub

TAXON_ID = "outshine:taxon:wcvp:3119485"
PROFILE = "triangleleaf bursage"

MATERIALS = {
    "triangleleaf bursage wood": PlantMaterial((0.181, 0.136, 0.082), 0.92),
    "triangleleaf bursage leaves": PlantMaterial(
        (0.185, 0.208, 0.106), 0.86,
        transmission=0.15,
    ),
}


def geometry(variant, detailed):
    return xeric_shrub(PROFILE, variant, detailed, tree=False)
