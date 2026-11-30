"""Thalassia testudinum shoots with strap-like leaves."""

from outshine.vegetation.plants._seagrass import seagrass_shoot

TAXON_ID = "outshine:taxon:wcvp:308879"
MATERIAL = "turtle grass"


def shoot(rng):
    return seagrass_shoot(MATERIAL, rng, length=0.25, width=0.013, segments=6)
