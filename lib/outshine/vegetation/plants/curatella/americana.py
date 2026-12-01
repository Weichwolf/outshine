"""Curatella americana, a crooked savanna tree with leathery obovate leaves."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2748841"
PROFILE_ID = "curatella-americana-1"

MATERIALS = {
    "curatella bark": PlantMaterial((0.254, 0.22, 0.179), 0.92, detail="eucalypt pale bark"),
    "curatella leaves": PlantMaterial(
        (0.102, 0.188, 0.048), 0.77,
        transmission=0.16,
        detail="leaf",
    ),
}


@cache
def curatella(variant, detailed):
    growth = (0.88, 1.0, 1.14, 0.92)[variant]
    trunk = AxisLevel(
        1,
        1.53 * growth,
        0.126 * growth,
        0.029,
        bend=(0.81, 1.06, 0.69, 1.18)[variant],
    )
    limbs = AxisLevel(
        (4, 5, 4, 5)[variant],
        2.09 * growth,
        0.083,
        0.012,
        radius_parent_ratio=0.89,
        first=0.42,
        last=0.92,
        attachment_jitter=0.43,
        angle=(1.41, 1.21, 1.38, 1.24)[variant],
        angle_tip=0.92,
        angle_variation=0.34,
        azimuth_variation=0.88,
        bend=0.64,
        bend_variation=0.56,
        upward_bias=0.26,
        tip_scale=0.69,
    )
    shoots = AxisLevel(
        8,
        0.90 * growth,
        0.024,
        0.004,
        radius_parent_ratio=0.78,
        first=0.36,
        last=0.99,
        attachment_jitter=0.33,
        angle=1.23,
        angle_tip=0.76,
        azimuth_variation=0.54,
        bend=0.44,
        bend_variation=0.33,
        upward_bias=0.31,
        leaf_internode=0.074,
        leaf_first=0.49,
        leaf_sky_alignment=0.44,
    )
    twigs = AxisLevel(
        (5, 6, 6, 4)[variant],
        0.44 * growth,
        0.006,
        0.0009,
        radius_parent_ratio=0.75,
        first=0.45,
        last=0.98,
        angle=1.15,
        angle_tip=0.82,
        azimuth_variation=0.42,
        bend=0.36,
        bend_variation=0.27,
        upward_bias=0.15,
        leaf_internode=0.048,
        leaf_first=0.36,
        leaf_sky_alignment=0.44,
    )
    blade = Blade(
        length=0.151,
        width=0.090,
        widest=0.65,
        lobes=7,
        lobe_depth=0.035,
        bend=0.33,
        fold=0.24,
        twist=0.16,
        petiole=0.010,
    )
    plan = PlantPlan(43518 + 173 * variant, (trunk, limbs, shoots, twigs), (blade,))
    return shrub_mesh(
        plan,
        "curatella bark",
        "curatella leaves",
        3,
        leaf_group=0 if detailed else 7,
    )
