"""Rounded grey mangrove crowns with pale leaf undersides and pencil roots."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._mangrove import MangroveForm

TAXON_ID = "outshine:taxon:wcvp:18454"
BARK = "grey mangrove bark"
FOLIAGE = "grey mangrove leaves"
LEAF_SIZE_M = (0.072, 0.028, 0.005)
FORMS = (
    MangroveForm(
        height=2.05, radius=0.071, bend=0.21, branch_length=1.58,
        seed_index=8, bark=BARK, foliage=FOLIAGE, prop_roots=False,
        leaf_size=LEAF_SIZE_M, root_reach_m=1.33, peg_height_m=(0.13, 0.3),
    ),
    MangroveForm(
        height=5.4, radius=0.159, bend=0.25, branch_length=3.1,
        seed_index=9, bark=BARK, foliage=FOLIAGE, prop_roots=False,
        leaf_size=LEAF_SIZE_M, root_reach_m=2.5, peg_height_m=(0.13, 0.3),
    ),
)
MATERIALS = {
    BARK: PlantMaterial((0.142, 0.122, 0.091), 0.91, detail="mangrove bark"),
    FOLIAGE: PlantMaterial(
        (0.086, 0.15, 0.061), 0.57, transmission=0.23, backface=(0.127, 0.153, 0.121),
    ),
}
