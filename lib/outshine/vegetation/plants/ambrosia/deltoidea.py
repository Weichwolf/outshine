"""Growth form of Ambrosia deltoidea."""

from outshine.vegetation.plants._xeric_shrub import xeric_shrub

TAXON_ID = "outshine:taxon:wcvp:3119485"
PROFILE = "triangleleaf bursage"


def geometry(variant, detailed):
    return xeric_shrub(PROFILE, variant, detailed, tree=False)
