"""Bladder saltbush with spreading woody axes and oval leaves."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2665906"
FOLIAGE = "Atriplex vesicaria foliage"

MATERIALS = {
    FOLIAGE: PlantMaterial((0.205, 0.249, 0.167), 0.89, transmission=0.16),
}


@cache
def bladder_saltbush(variant, detailed):
    growth = (0.73, 0.95, 1.15, 1.06)[variant]
    base = AxisLevel(1, 0.11 * growth, 0.020, 0.007, bend=0.24)
    branches = AxisLevel(
        11,
        0.49 * growth,
        0.009,
        0.0017,
        radius_parent_ratio=0.86,
        first=0.10,
        last=0.90,
        angle=(1.31, 1.17, 0.99, 1.27)[variant],
        angle_tip=0.57,
        bend=0.34,
        upward_bias=0.25,
        azimuth_variation=0.34,
        length_shape="rounded",
        tip_scale=0.66,
    )
    shoots = AxisLevel(
        12 if detailed else 7,
        0.21 * growth,
        0.0018,
        0.00042,
        radius_parent_ratio=0.73,
        first=0.18,
        last=0.96,
        angle=0.96,
        bend=0.21,
        upward_bias=0.34,
        leaf_internode=0.017 if detailed else 0.033,
        leaf_first=0.26,
        leaf_sky_alignment=0.46,
        arrangement="spiral",
    )
    blade = Blade(
        length=0.023 if detailed else 0.041,
        width=0.0085 if detailed else 0.018,
        widest=0.64,
        lobes=0,
        bend=0.19,
        petiole=0.002,
    )
    return shrub_product(
        PlantPlan(47602 + 197 * variant, (base, branches, shoots), (blade,)),
        FOLIAGE,
        detailed,
    )
