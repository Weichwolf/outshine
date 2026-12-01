"""Forest-floor growth form of Vaccinium vitis-idaea."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._field_shrub import field_shrub

TAXON_ID = "outshine:taxon:wcvp:2457314"
MATERIAL = "lingonberry leaves"

MATERIALS = {
    MATERIAL: PlantMaterial((0.079, 0.177, 0.046), 0.49, transmission=0.19),
}


def geometry(form, detailed):
    return field_shrub(
        form, detailed, seed=24872, length=0.045, width=0.027, height=0.17
    )
