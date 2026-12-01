"""Fine green shoots and arched scaffolds of Retama sphaerocarpa."""

from functools import cache

from outshine.vegetation import AxisLevel
from outshine.vegetation.plants._stem_crown import stem_crown

from ._materials import BARK, SHOOTS

TAXON_ID = "outshine:taxon:wcvp:2428979"


@cache
def geometry(form, detailed):
    height = (1.15, 1.31, 1.24, 1.39)[form]
    root = AxisLevel(1, 0.16, 0.024, 0.008, bend=0.19)
    branches = AxisLevel(
        15,
        height,
        0.011,
        0.0024,
        radius_parent_ratio=0.72,
        first=0.10,
        last=0.86,
        angle=1.06,
        angle_tip=0.47,
        azimuth_variation=0.63,
        bend=-0.51,
        bend_variation=0.26,
        length_shape="rounded",
        tip_scale=0.63,
    )
    sprays = AxisLevel(
        11 if detailed else 7,
        0.47 * height,
        0.0031,
        0.00058,
        radius_parent_ratio=0.76,
        first=0.23,
        last=0.98,
        angle=0.64,
        bend=-0.51,
        bend_variation=0.18,
        length_shape="rounded",
        tip_scale=0.68,
    )
    tips = AxisLevel(
        6 if detailed else 3,
        0.22 * height,
        0.00115,
        0.00031,
        radius_parent_ratio=0.82,
        first=0.22,
        last=0.98,
        angle=0.55,
        bend=-0.48,
        bend_variation=0.23,
    )
    return stem_crown(
        17471 + 197 * form,
        (root, branches, sprays, tips),
        BARK,
        SHOOTS,
        detailed,
    )
