"""Coastal growth forms of Rhizophora mangle."""

from outshine.vegetation.plants._mangrove import MangroveForm

TAXON_ID = "outshine:taxon:wcvp:2523199"
BARK = "red mangrove bark"
FOLIAGE = "red mangrove leaves"
FORMS = (
    MangroveForm(
        height=1.65,
        radius=0.095,
        bend=0.29,
        branch_length=2.1,
        seed_index=0,
        bark=BARK,
        foliage=FOLIAGE,
        prop_roots=True,
    ),
    MangroveForm(
        height=2.65,
        radius=0.13,
        bend=0.46,
        branch_length=2.65,
        seed_index=1,
        bark=BARK,
        foliage=FOLIAGE,
        prop_roots=True,
    ),
)
