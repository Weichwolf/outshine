"""Retama raetam growth forms."""

from functools import cache

from outshine.vegetation import AxisLevel
from outshine.vegetation.plants._stem_crown import stem_crown

from ._materials import BARK, SHOOTS

RETAMA_TAXON = "outshine:taxon:wcvp:2419228"


RETAMA_PROFILE = "wadi-white-broom-1"


@cache
def white_broom(variant, detailed):
    growth = (0.88, 1.04, 0.79, 1.15)[variant]
    root = AxisLevel(1, 0.12 * growth, 0.028, 0.009, bend=0.19)
    limbs = AxisLevel(
        12,
        0.75 * growth,
        0.009,
        0.0022,
        radius_parent_ratio=0.74,
        first=0.11,
        last=0.81,
        angle=(1.32, 1.14, 1.44, 0.98)[variant],
        angle_tip=0.79,
        azimuth_variation=0.51,
        upward_bias=0.09,
        bend=0.46,
        length_shape="rounded",
        tip_scale=0.72,
    )
    sprays = AxisLevel(
        9,
        0.40 * growth,
        0.0028,
        0.00063,
        radius_parent_ratio=0.77,
        first=0.28,
        last=0.96,
        angle=0.61,
        bend=-0.46,
        bend_variation=0.23,
        length_shape="rounded",
        tip_scale=0.74,
    )
    tips = AxisLevel(
        7 if detailed else 2,
        0.22 * growth,
        0.00085 if detailed else 0.00125,
        0.00034 if detailed else 0.00068,
        radius_parent_ratio=0.80,
        first=0.31,
        last=0.95,
        angle=0.50,
        bend=-0.59,
    )
    return stem_crown(
        51677 + 59 * variant,
        (root, limbs, sprays, tips),
        BARK,
        SHOOTS,
        detailed,
    )
