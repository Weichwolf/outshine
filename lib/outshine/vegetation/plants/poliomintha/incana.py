"""Poliomintha incana."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:162266"

MATERIALS = {
    "frosted mint leaves": PlantMaterial((0.18, 0.225, 0.151), 0.87, transmission=0.17),
}


@cache
def frosted_mint(variant, detailed):
    growth = (0.74, 0.91, 1.05, 1.19)[variant]
    base = AxisLevel(1, 0.16 * growth, 0.019, 0.0085, bend=0.19)
    limbs = AxisLevel(
        11,
        0.46 * growth,
        0.0072,
        0.0018,
        radius_parent_ratio=0.75,
        angle=0.66,
        angle_tip=0.40,
        first=0.19,
        last=0.91,
        bend=0.14,
        azimuth_variation=0.40,
        upward_bias=0.26,
        length_shape="rounded",
        tip_scale=0.67,
    )
    shoots = AxisLevel(
        10 if detailed else 6,
        0.21 * growth,
        0.0018,
        0.00043,
        radius_parent_ratio=0.74,
        first=0.28,
        last=0.98,
        angle=0.70,
        bend=0.18,
        upward_bias=0.29,
        leaf_internode=0.018 if detailed else 0.032,
        leaf_first=0.31,
        leaf_sky_alignment=0.41,
        arrangement="opposite",
    )
    leaves = Blade(
        length=0.024 if detailed else 0.040,
        width=0.0068 if detailed else 0.012,
        lobes=0,
        fold=0.15,
        petiole=0.0012,
    )
    plan = PlantPlan(31966 + 149 * variant, (base, limbs, shoots), (leaves,))
    return shrub_product(plan, "frosted mint leaves", detailed)
