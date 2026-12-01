"""Round-leaved holm oak forms for open Iberian woodland."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import Blade

from ._evergreen import spreading_oak

TAXON_ID = "outshine:taxon:wcvp:174888"
BARK = "holm oak bark"
LEAVES = "holm oak leaves"
DIMENSIONS = ((5.65, 0.31, 6.30), (6.55, 0.28, 5.95))

MATERIALS = {
    BARK: PlantMaterial((0.097, 0.086, 0.074), 0.91, detail="oak bark"),
    LEAVES: PlantMaterial(
        (0.094, 0.12, 0.058), 0.76,
        transmission=0.12,
        backface=(0.235, 0.251, 0.19),
        detail="leaf",
    ),
}


def plan(form):
    blade = Blade(
        length=(0.039, 0.046)[form],
        width=(0.025, 0.026)[form],
        widest=0.52,
        lobes=0,
        fold=0.19,
        bend=0.23,
        petiole=0.0035,
    )
    return spreading_oak(83011 + form * 401, DIMENSIONS[form], blade, upright=0.0)
