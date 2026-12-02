"""Stilt-rooted Rhizophora apiculata in Indo-West Pacific mangroves."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._mangrove import MangroveForm

TAXON_ID = "outshine:taxon:wcvp:2522859"
BARK = "bakau minyak bark"
FOLIAGE = "bakau minyak leaves"
LEAF_SIZE_M = (0.127, 0.054, 0.020)
FORMS = (
    MangroveForm(
        height=3.0, radius=0.082, bend=0.21, branch_length=1.83,
        seed_index=4, bark=BARK, foliage=FOLIAGE, prop_roots=True,
        leaf_size=LEAF_SIZE_M, root_reach_m=1.48,
    ),
    MangroveForm(
        height=7.4, radius=0.168, bend=0.19, branch_length=3.25,
        seed_index=5, bark=BARK, foliage=FOLIAGE, prop_roots=True,
        leaf_size=LEAF_SIZE_M, root_reach_m=2.5,
    ),
)
MATERIALS = {
    BARK: PlantMaterial((0.108, 0.073, 0.053), 0.88, detail="mangrove bark"),
    FOLIAGE: PlantMaterial((0.066, 0.137, 0.036), 0.48, transmission=0.23),
}
