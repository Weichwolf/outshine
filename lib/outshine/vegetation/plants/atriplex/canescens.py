"""Atriplex canescens."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2665120"

MATERIALS = {
    "saltbush leaves": PlantMaterial((0.221, 0.26, 0.191), 0.89, transmission=0.16),
}


@cache
def fourwing_saltbush(variant, detailed):
    growth = (0.73, 0.96, 1.25, 1.04)[variant]
    base = AxisLevel(1, 0.24 * growth, 0.033, 0.013, bend=0.24)
    limbs = AxisLevel(
        10,
        0.92 * growth,
        0.013,
        0.003,
        radius_parent_ratio=0.75,
        first=0.12,
        last=0.89,
        angle=(0.93, 1.02, 0.83, 1.15)[variant],
        angle_tip=0.46,
        azimuth_variation=0.37,
        bend=0.26,
        upward_bias=0.27,
        length_shape="rounded",
        tip_scale=0.65,
    )
    shoots = AxisLevel(
        15 if detailed else 8,
        0.33 * growth,
        0.0037,
        0.00059,
        radius_parent_ratio=0.73,
        first=0.26,
        last=0.95,
        angle=0.91,
        bend=0.21,
        upward_bias=0.31,
        leaf_internode=0.023 if detailed else 0.045,
        leaf_first=0.30,
        leaf_sky_alignment=0.36,
        arrangement="spiral",
    )
    leaves = Blade(
        length=0.038 if detailed else 0.060,
        width=0.0070 if detailed else 0.0150,
        widest=0.63,
        lobes=0,
        fold=0.15,
        petiole=0.0019,
    )
    plan = PlantPlan(81023 + 197 * variant, (base, limbs, shoots), (leaves,))
    return shrub_product(plan, "saltbush leaves", detailed)
