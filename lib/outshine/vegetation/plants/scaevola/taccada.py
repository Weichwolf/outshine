"""Spreading salt-tolerant shrub with fleshy obovate leaf clusters."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2589099"
PROFILE = "scaevola-taccada-1"
FOLIAGE = "Scaevola taccada foliage"

MATERIALS = {
    FOLIAGE: PlantMaterial(
        (0.08, 0.219, 0.045), 0.54,
        transmission=0.16,
        backface=(0.131, 0.267, 0.07),
    ),
}


@cache
def beach_naupaka(variant, detailed):
    scale = (0.80, 1.02, 1.18, 0.92)[variant]
    stem = AxisLevel(1, 0.29 * scale, 0.026, 0.008, bend=0.20)
    limbs = AxisLevel(
        12,
        1.33 * scale,
        0.013,
        0.003,
        radius_parent_ratio=0.82,
        first=0.08,
        last=0.92,
        angle=(1.04, 0.94, 0.86, 1.15)[variant],
        angle_tip=0.59,
        angle_variation=0.26,
        azimuth_variation=0.65,
        bend=0.27,
        upward_bias=0.30,
        tip_scale=0.75,
        length_shape="rounded",
    )
    tips = AxisLevel(
        12,
        0.48 * scale,
        0.003,
        0.0006,
        radius_parent_ratio=0.79,
        first=0.27,
        last=0.98,
        angle=0.98,
        angle_tip=0.55,
        bend=0.28,
        upward_bias=0.37,
        angle_variation=0.26,
        azimuth_variation=0.61,
        tip_scale=0.83,
        length_shape="rounded",
        leaf_first=0.40,
        leaf_internode=0.026,
        leaf_sky_alignment=0.61,
        arrangement="spiral",
    )
    blade = Blade(
        length=0.133,
        width=0.066,
        petiole=0.008,
        widest=0.72,
        bend=-0.14,
        fold=0.095,
        lobes=0,
    )
    return shrub_product(
        PlantPlan(47835 + 91 * variant, (stem, limbs, tips), (blade,)),
        FOLIAGE,
        detailed,
        leaf_group=7,
    )
