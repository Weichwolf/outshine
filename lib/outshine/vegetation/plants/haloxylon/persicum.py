"""Haloxylon persicum growth forms."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel
from outshine.vegetation.plants._stem_crown import stem_crown

SAXAUL_TAXON = "outshine:taxon:wcvp:2838918"


SAXAUL_PROFILE = "wadi-white-saxaul-1"

MATERIALS = {
    "saxaul bark": PlantMaterial((0.147, 0.112, 0.071), 0.87),
    "saxaul shoots": PlantMaterial((0.123, 0.15, 0.07), 0.76),
}


@cache
def white_saxaul(variant, detailed):
    growth = (0.80, 1.0, 1.16, 0.92)[variant]
    root = AxisLevel(1, (0.13, 0.22, 0.31, 0.15)[variant], 0.033, 0.009, bend=0.46)
    limbs = AxisLevel(
        8,
        0.66 * growth,
        0.012,
        0.0024,
        radius_parent_ratio=0.73,
        first=0.16,
        last=0.90,
        angle=(1.46, 1.31, 0.94, 1.53)[variant],
        angle_tip=(1.03, 0.92, 0.61, 1.12)[variant],
        azimuth_variation=0.65,
        bend=0.25,
        upward_bias=0.08,
        length_shape="rounded",
    )
    green = AxisLevel(
        10,
        0.29 * growth,
        0.0034,
        0.00095,
        radius_parent_ratio=0.77,
        first=0.28,
        last=0.97,
        angle=0.81,
        bend=-0.30,
        tip_scale=0.70,
    )
    tips = AxisLevel(
        9 if detailed else 2,
        0.17 * growth,
        0.0011 if detailed else 0.0016,
        0.00042 if detailed else 0.00078,
        radius_parent_ratio=0.78,
        first=0.26,
        last=0.96,
        angle=0.69,
        bend=-0.62,
    )
    return stem_crown(
        24731 + 47 * variant,
        (root, limbs, green, tips),
        "saxaul bark",
        "saxaul shoots",
        detailed,
    )
