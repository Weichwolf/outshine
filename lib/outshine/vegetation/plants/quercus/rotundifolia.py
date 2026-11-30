"""Round-leaved holm oak forms for open Iberian woodland."""

from outshine.vegetation import Blade

from ._evergreen import spreading_oak

TAXON_ID = "outshine:taxon:wcvp:174888"
BARK = "holm oak bark"
LEAVES = "holm oak leaves"
DIMENSIONS = ((5.65, 0.31, 6.30), (6.55, 0.28, 5.95))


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
