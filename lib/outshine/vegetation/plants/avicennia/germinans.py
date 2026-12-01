"""Coastal growth forms of Avicennia germinans."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._mangrove import MangroveForm

TAXON_ID = "outshine:taxon:wcvp:18443"
BARK = "black mangrove bark"
FOLIAGE = "black mangrove leaves"
FORMS = (
    MangroveForm(
        height=1.95,
        radius=0.14,
        bend=0.32,
        branch_length=2.19,
        seed_index=2,
        bark=BARK,
        foliage=FOLIAGE,
        prop_roots=False,
    ),
    MangroveForm(
        height=3.25,
        radius=0.18,
        bend=0.49,
        branch_length=2.72,
        seed_index=3,
        bark=BARK,
        foliage=FOLIAGE,
        prop_roots=False,
    ),
)

MATERIALS = {
    BARK: PlantMaterial((0.087, 0.074, 0.062), 0.91, detail="mangrove bark"),
    FOLIAGE: PlantMaterial((0.097, 0.166, 0.057), 0.56, transmission=0.22),
}
