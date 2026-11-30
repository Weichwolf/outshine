"""Halodule wrightii shoots with strap-like leaves."""

from outshine.vegetation.plants._seagrass import seagrass_shoot

TAXON_ID = "outshine:taxon:wcvp:308065"
MATERIAL = "shoal grass"


def shoot(rng):
    return seagrass_shoot(MATERIAL, rng, length=0.17, width=0.003, segments=4)
