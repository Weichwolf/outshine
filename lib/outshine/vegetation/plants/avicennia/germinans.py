"""Coastal growth forms of Avicennia germinans."""

from outshine.vegetation.plants._mangrove import MangroveForm

TAXON_ID = "outshine:taxon:wcvp:18443"
BARK = "black mangrove bark"
FOLIAGE = "black mangrove leaves"
FORMS = (
    MangroveForm(
        height=1.95,
        radius=0.14,
        bend=0.32,
        branch_length=2.19,
        seed_index=2,
        bark=BARK,
        foliage=FOLIAGE,
        prop_roots=False,
    ),
    MangroveForm(
        height=3.25,
        radius=0.18,
        bend=0.49,
        branch_length=2.72,
        seed_index=3,
        bark=BARK,
        foliage=FOLIAGE,
        prop_roots=False,
    ),
)
