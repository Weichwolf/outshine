"""Avicennia alba with narrow leaves and aerating roots."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._mangrove import MangroveForm

TAXON_ID = "outshine:taxon:wcvp:18435"
BARK = "api api putih bark"
FOLIAGE = "api api putih leaves"
LEAF_SIZE_M = (0.122, 0.038, 0.014)
FORMS = (
    MangroveForm(
        height=2.5, radius=0.067, bend=0.28, branch_length=1.7,
        seed_index=6, bark=BARK, foliage=FOLIAGE, prop_roots=False,
        leaf_size=LEAF_SIZE_M, root_reach_m=1.43, peg_height_m=(0.12, 0.26),
    ),
    MangroveForm(
        height=6.7, radius=0.145, bend=0.32, branch_length=3.12,
        seed_index=7, bark=BARK, foliage=FOLIAGE, prop_roots=False,
        leaf_size=LEAF_SIZE_M, root_reach_m=2.3, peg_height_m=(0.12, 0.26),
    ),
)
MATERIALS = {
    BARK: PlantMaterial((0.13, 0.111, 0.087), 0.91, detail="mangrove bark"),
    FOLIAGE: PlantMaterial(
        (0.085, 0.166, 0.048), 0.53, transmission=0.22, backface=(0.118, 0.156, 0.117),
    ),
}
