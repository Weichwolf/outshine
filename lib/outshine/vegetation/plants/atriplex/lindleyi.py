"""Lindley's saltbush, a low annual with spreading leafy stems."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2665452"
FOLIAGE = "Atriplex lindleyi foliage"

MATERIALS = {
    FOLIAGE: PlantMaterial((0.168, 0.235, 0.12), 0.85, transmission=0.22),
}


@cache
def lindley_saltbush(variant, detailed):
    growth = (0.68, 0.86, 1.12, 0.94)[variant]
    base = AxisLevel(1, 0.062 * growth, 0.0062, 0.0023, bend=0.17)
    branches = AxisLevel(
        12 if detailed else 10,
        0.34 * growth,
        0.0025,
        0.00052,
        radius_parent_ratio=0.83,
        first=0.12,
        last=0.92,
        angle=(1.33, 1.16, 0.98, 1.39)[variant],
        angle_tip=0.90,
        bend=0.29,
        upward_bias=0.22,
        azimuth_variation=0.49,
        length_shape="rounded",
        tip_scale=0.70,
        leaf_internode=0.017 if detailed else 0.023,
        leaf_first=0.43,
        leaf_sky_alignment=0.50,
        arrangement="spiral",
    )
    shoots = AxisLevel(
        7 if detailed else 6,
        0.132 * growth,
        0.0012,
        0.00022,
        radius_parent_ratio=0.74,
        first=0.12,
        last=0.84,
        angle=1.17,
        angle_tip=0.83,
        bend=0.16,
        upward_bias=0.18,
        leaf_internode=0.013 if detailed else 0.017,
        leaf_first=0.18,
        leaf_sky_alignment=0.53,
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
        PlantPlan(58104 + 307 * variant, (base, branches, shoots), (blade,)),
        FOLIAGE,
        detailed,
        leaf_group=96,
    )
