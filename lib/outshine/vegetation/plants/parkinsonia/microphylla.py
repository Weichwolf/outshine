"""Growth form of Parkinsonia microphylla."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._xeric_shrub import xeric_shrub

TAXON_ID = "outshine:taxon:wcvp:2531007"
PROFILE = "foothill palo verde"

MATERIALS = {
    "foothill palo verde wood": PlantMaterial((0.153, 0.169, 0.056), 0.88),
    "foothill palo verde leaves": PlantMaterial((0.232, 0.254, 0.04), 0.78, transmission=0.19),
}


def geometry(variant, detailed):
    return xeric_shrub(PROFILE, variant, detailed, tree=True)
