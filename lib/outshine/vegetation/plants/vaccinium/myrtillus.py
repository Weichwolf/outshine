"""Forest-floor growth form of Vaccinium myrtillus."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._field_shrub import field_shrub

TAXON_ID = "outshine:taxon:wcvp:2457648"
MATERIAL = "bilberry leaves"

MATERIALS = {
    MATERIAL: PlantMaterial((0.126, 0.226, 0.057), 0.62, transmission=0.27),
}


def geometry(form, detailed):
    return field_shrub(
        form, detailed, seed=24493, length=0.063, width=0.037, height=0.26
    )
