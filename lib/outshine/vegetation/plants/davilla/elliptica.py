"""Davilla elliptica in its erect, low savanna shrub form."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2758407"
PROFILE_ID = "davilla-elliptica-1"

MATERIALS = {
    "davilla leaves": PlantMaterial(
        (0.137, 0.213, 0.068), 0.84,
        transmission=0.19,
        detail="leaf",
    ),
}


@cache
def davilla(variant, detailed):
    growth = (0.81, 1.0, 1.08, 1.18)[variant]
    base = AxisLevel(1, 0.19 * growth, 0.016, 0.008, bend=0.23)
    stems = AxisLevel(
        (9, 11, 8, 11)[variant],
        0.97 * growth,
        0.011,
        0.0019,
        radius_parent_ratio=0.84,
        first=0.15,
        last=0.83,
        attachment_jitter=0.33,
        angle=(0.98, 1.15, 0.73, 1.02)[variant],
        angle_tip=0.57,
        azimuth_variation=0.44,
        bend=0.29,
        bend_variation=0.22,
        upward_bias=0.23,
        leaf_internode=0.051,
        leaf_first=0.33,
    )
    twigs = AxisLevel(
        7,
        0.35 * growth,
        0.0038,
        0.00065,
        radius_parent_ratio=0.76,
        first=0.29,
        last=0.94,
        angle=0.97,
        bend=0.29,
        upward_bias=0.21,
        leaf_internode=0.029,
        leaf_first=0.29,
        leaf_sky_alignment=0.48,
    )
    blade = Blade(
        length=0.073,
        width=0.037,
        widest=0.55,
        lobes=8,
        lobe_depth=0.035,
        bend=0.24,
        fold=0.18,
        petiole=0.006,
    )
    plan = PlantPlan(67812 + 269 * variant, (base, stems, twigs), (blade,))
    return shrub_mesh(
        plan,
        "dune shrub wood",
        "davilla leaves",
        3,
        leaf_group=0 if detailed else 5,
    )
