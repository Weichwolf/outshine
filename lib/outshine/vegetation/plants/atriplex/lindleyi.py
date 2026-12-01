"""Lindley's saltbush, a low annual with spreading leafy stems."""

from functools import cache

from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2665452"
FOLIAGE = "Atriplex lindleyi foliage"


@cache
def lindley_saltbush(variant, detailed):
    growth = (0.68, 0.86, 1.12, 0.94)[variant]
    base = AxisLevel(1, 0.062 * growth, 0.0062, 0.0023, bend=0.17)
    branches = AxisLevel(
        9 if detailed else 7,
        0.235 * growth,
        0.0025,
        0.00052,
        first=0.12,
        last=0.92,
        angle=(1.24, 1.09, 0.86, 1.29)[variant],
        angle_tip=0.42,
        bend=0.38,
        upward_bias=0.36,
        azimuth_variation=0.49,
        length_shape="rounded",
        tip_scale=0.70,
        leaf_internode=0.014 if detailed else 0.021,
        leaf_first=0.20,
        leaf_sky_alignment=0.50,
        arrangement="spiral",
    )
    blade = Blade(
        length=0.031 if detailed else 0.044,
        width=0.014 if detailed else 0.020,
        widest=0.66,
        lobes=5,
        lobe_depth=0.12,
        bend=0.21,
        petiole=0.0028,
    )
    return shrub_product(
        PlantPlan(58104 + 307 * variant, (base, branches), (blade,)),
        FOLIAGE,
        detailed,
    )
