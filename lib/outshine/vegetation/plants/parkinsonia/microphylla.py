"""Growth form of Parkinsonia microphylla."""

from outshine.vegetation.plants._xeric_shrub import xeric_shrub

TAXON_ID = "outshine:taxon:wcvp:2531007"
PROFILE = "foothill palo verde"


def geometry(variant, detailed):
    return xeric_shrub(PROFILE, variant, detailed, tree=True)
