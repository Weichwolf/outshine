"""Growth forms of Eucalyptus miniata."""

from ._crown import CrownForm

TAXON_ID = "outshine:taxon:wcvp:73382"
FORMS = (
    CrownForm(
        height=9.5,
        stem_radius=0.19,
        stem_bend=0.19,
        branches=8,
        branch_length=3.75,
        crown_start=0.29,
        leaf_length=0.132,
        leaf_width=0.024,
        seed=84219,
        bark_split=True,
        foliage="woollybutt leaves",
    ),
    CrownForm(
        height=12.0,
        stem_radius=0.27,
        stem_bend=-0.21,
        branches=10,
        branch_length=4.0,
        crown_start=0.36,
        leaf_length=0.145,
        leaf_width=0.028,
        seed=84332,
        bark_split=True,
        foliage="woollybutt leaves",
    ),
)
