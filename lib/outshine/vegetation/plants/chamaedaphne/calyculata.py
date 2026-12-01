"""Evergreen leatherleaf with upright leafy sprays on peat."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2715460"
SPECIES = "leatherleaf"
FOLIAGE = "leatherleaf foliage"
AUTUMN = "leatherleaf bronze foliage"
BARK = "leatherleaf stem"
MATERIALS = {
    BARK: PlantMaterial((0.141, 0.075, 0.039), 0.89),
    FOLIAGE: PlantMaterial(
        (0.102, 0.147, 0.041), 0.62, transmission=0.14, backface=(0.168, 0.136, 0.059),
    ),
    AUTUMN: PlantMaterial(
        (0.186, 0.108, 0.048), 0.68, transmission=0.12, backface=(0.181, 0.111, 0.051),
    ),
}


@cache
def geometry(form, detailed):
    size = (0.81, 1.15)[form]
    base = AxisLevel(1, 0.12 * size, 0.007, 0.003, bend=0.24)
    stems = AxisLevel(
        9, 0.35 * size, 0.0036, 0.001, first=0.08, last=0.98,
        radius_parent_ratio=0.70, length_shape="rounded", tip_scale=0.67,
        angle=1.1, angle_tip=0.67, angle_variation=0.33, azimuth_variation=0.82,
        bend=0.46, upward_bias=0.26, leaf_first=0.36, leaf_internode=0.033,
    )
    shoots = AxisLevel(
        4, 0.155 * size, 0.0015, 0.00034, first=0.39, last=0.89, tip_scale=0.72,
        radius_parent_ratio=0.57, angle=0.79, angle_tip=0.55, angle_variation=0.29,
        azimuth_variation=1.21, bend=0.20, upward_bias=0.29,
        leaf_first=0.18, leaf_internode=0.020, leaf_sky_alignment=0.57,
    )
    blade = Blade(length=0.032, width=0.011, petiole=0.002, fold=0.13, lobes=0)
    plan = PlantPlan(85371 + 193 * form, (base, stems, shoots), (blade,))
    parts, radius = shrub_product(plan, FOLIAGE, detailed, leaf_group=8)
    parts[BARK] = parts.pop("dune shrub wood")
    return parts, radius
