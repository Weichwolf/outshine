"""Evergreen cork oak forms with longer oval foliage and thick bark."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import Blade

from ._evergreen import spreading_oak

TAXON_ID = "outshine:taxon:wcvp:175312"
BARK = "cork oak bark"
LEAVES = "cork oak leaves"
DIMENSIONS = ((6.25, 0.34, 6.55), (7.20, 0.30, 6.10))

MATERIALS = {
    BARK: PlantMaterial((0.129, 0.101, 0.077), 0.95, detail="oak bark"),
    LEAVES: PlantMaterial(
        (0.08, 0.118, 0.059), 0.71,
        transmission=0.14,
        backface=(0.22, 0.243, 0.189),
        detail="leaf",
    ),
}


def plan(form):
    blade = Blade(
        length=(0.052, 0.058)[form],
        width=(0.029, 0.033)[form],
        widest=0.47,
        lobes=5,
        lobe_depth=0.07,
        fold=0.25,
        bend=0.31,
        petiole=0.009,
    )
    return spreading_oak(38171 + form * 503, DIMENSIONS[form], blade, upright=0.13)
