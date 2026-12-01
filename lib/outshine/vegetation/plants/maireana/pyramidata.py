"""Black bluebush with open woody branches and very small, mealy leaves."""

from functools import cache

from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2372754"
FOLIAGE = "Maireana pyramidata foliage"


@cache
def black_bluebush(variant, detailed):
    growth = (0.76, 0.94, 1.19, 1.04)[variant]
    trunk = AxisLevel(1, 0.14 * growth, 0.020, 0.007, bend=0.28)
    branches = AxisLevel(
        12,
        0.77 * growth,
        0.009,
        0.0021,
        radius_parent_ratio=0.88,
        first=0.10,
        last=0.94,
        angle=(1.17, 1.08, 0.98, 1.30)[variant],
        angle_tip=0.53,
        bend=0.38,
        upward_bias=0.17,
        azimuth_variation=0.41,
        length_shape="rounded",
        tip_scale=0.62,
    )
    sprays = AxisLevel(
        16 if detailed else 10,
        0.235 * growth,
        0.0017,
        0.00038,
        radius_parent_ratio=0.75,
        first=0.22,
        last=0.96,
        angle=1.02,
        bend=0.16,
        upward_bias=0.25,
        leaf_internode=0.0058 if detailed else 0.024,
        leaf_first=0.25,
        leaf_sky_alignment=0.29,
        arrangement="spiral",
    )
    # Individual fleshy blades resolve up close. The coarse surface covers small sprays.
    blade = Blade(
        length=0.0057 if detailed else 0.038,
        width=0.0019 if detailed else 0.017,
        widest=0.58,
        lobes=0,
        bend=0.28,
        petiole=0.00045,
    )
    return shrub_product(
        PlantPlan(37231 + 229 * variant, (trunk, branches, sprays), (blade,)),
        FOLIAGE,
        detailed,
        leaf_group=120,
    )
