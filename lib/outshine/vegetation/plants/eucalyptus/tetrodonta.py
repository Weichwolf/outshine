"""Growth forms of Eucalyptus tetrodonta."""

from outshine.materials.plant import PlantMaterial

from ._crown import CrownForm

TAXON_ID = "outshine:taxon:wcvp:74033"
FORMS = (
    CrownForm(
        height=10.6,
        stem_radius=0.17,
        stem_bend=0.13,
        branches=8,
        branch_length=3.15,
        crown_start=0.41,
        leaf_length=0.16,
        leaf_width=0.023,
        seed=84445,
        bark_split=False,
        foliage="stringybark leaves",
    ),
    CrownForm(
        height=13.8,
        stem_radius=0.23,
        stem_bend=-0.14,
        branches=9,
        branch_length=3.55,
        crown_start=0.47,
        leaf_length=0.173,
        leaf_width=0.029,
        seed=84558,
        bark_split=False,
        foliage="stringybark leaves",
    ),
)

MATERIALS = {
    "stringybark leaves": PlantMaterial(
        (0.124, 0.192, 0.071), 0.79,
        transmission=0.25,
        detail="leaf",
    ),
}
