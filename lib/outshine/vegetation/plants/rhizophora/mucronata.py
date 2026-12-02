"""Young and established loop-root mangroves of the Indo-West Pacific."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._mangrove import MangroveForm, StiltRoots

TAXON_ID = "outshine:taxon:wcvp:2523209"
BARK = "loop-root mangrove bark"
FOLIAGE = "loop-root mangrove leaves"
LEAF_SIZE_M = (0.131, 0.066, 0.026)
SPACING_M = (1.30, 1.65)
FORMS = (
    MangroveForm(
        height=4.4, radius=0.051, bend=0.28, branch_length=1.72,
        seed_index=14, bark=BARK, foliage=FOLIAGE, prop_roots=True,
        leaf_size=LEAF_SIZE_M, leaf_first=0.47, leaf_arrangement="decussate",
        root_reach_m=2.00,
        stilt_roots=StiltRoots(16, (0.014, 0.033), (0.08, 0.34)),
    ),
    MangroveForm(
        height=7.0, radius=0.087, bend=0.29, branch_length=2.56,
        seed_index=15, bark=BARK, foliage=FOLIAGE, prop_roots=True,
        leaf_size=LEAF_SIZE_M, leaf_first=0.47, leaf_arrangement="decussate",
        root_reach_m=2.68,
        stilt_roots=StiltRoots(22, (0.020, 0.048), (0.12, 0.43)),
    ),
)
MATERIALS = {
    BARK: PlantMaterial((0.095, 0.063, 0.046), 0.85, detail="mangrove bark"),
    FOLIAGE: PlantMaterial((0.061, 0.139, 0.038), 0.46, transmission=0.24),
}
