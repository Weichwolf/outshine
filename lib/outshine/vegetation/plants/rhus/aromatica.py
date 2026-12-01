"""Rhus aromatica var. aromatica."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:3258308"

MATERIALS = {
    "skunkbush leaves": PlantMaterial((0.122, 0.195, 0.073), 0.76, transmission=0.23),
}


@cache
def skunkbush(variant, detailed):
    growth = (0.86, 1.0, 0.73, 1.18)[variant]
    base = AxisLevel(1, 0.20 * growth, 0.036, 0.016, bend=0.24)
    limbs = AxisLevel(
        9,
        1.08 * growth,
        0.015,
        0.0036,
        radius_parent_ratio=0.75,
        first=0.08,
        last=0.82,
        angle=(1.23, 1.40, 1.11, 1.16)[variant],
        angle_tip=0.66,
        azimuth_variation=0.42,
        bend=0.41,
        upward_bias=0.16,
        length_shape="rounded",
        tip_scale=0.60,
        leaf_internode=0.088 if detailed else 0.13,
        leaf_first=0.54,
        leaf_sky_alignment=0.49,
    )
    shoots = AxisLevel(
        12 if detailed else 7,
        0.37 * growth,
        0.0041,
        0.00078,
        radius_parent_ratio=0.74,
        first=0.32,
        last=0.97,
        angle=0.93,
        bend=0.29,
        upward_bias=0.21,
        leaf_internode=0.023 if detailed else 0.057,
        leaf_first=0.27,
        leaf_sky_alignment=0.48,
        arrangement="spiral",
    )
    leaves = Blade(
        length=0.038 if detailed else 0.054,
        width=0.025 if detailed else 0.038,
        widest=0.73,
        lobes=3,
        lobe_depth=0.22,
        fold=0.19,
        petiole=0.006,
    )
    plan = PlantPlan(15692 + 313 * variant, (base, limbs, shoots), (leaves,))
    return shrub_product(plan, "skunkbush leaves", detailed, compound=True)
