"""Forest-floor growth form of Empetrum nigrum."""

from outshine.vegetation.plants._field_shrub import field_shrub

TAXON_ID = "outshine:taxon:wcvp:2788473"
MATERIAL = "crowberry leaves"


def geometry(form, detailed):
    return field_shrub(
        form, detailed, seed=25251, length=0.031, width=0.014, height=0.106
    )
