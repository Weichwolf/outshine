"""Low, spreading ridge form of Metrosideros polymorpha."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:126494"
BARK = "Metrosideros polymorpha bark"
FOLIAGE = "Metrosideros polymorpha foliage"
MATERIALS = {
    BARK: PlantMaterial((0.107, 0.081, 0.058), 0.89),
    FOLIAGE: PlantMaterial(
        (0.089, 0.153, 0.036), 0.51, transmission=0.12, backface=(0.13, 0.17, 0.07)
    ),
}


@cache
def ridge_plan(form):
    height = (0.98, 1.19, 1.26, 1.45)[form]
    stem = AxisLevel(1, 0.39 * height, 0.033, 0.009, bend=0.36, bend_variation=0.16)
    limbs = AxisLevel(
        10, height, 0.016, 0.0023, radius_parent_ratio=0.68,
        first=0.11, last=0.90, length_shape="rounded", tip_scale=0.62,
        angle=1.28, angle_tip=0.67, angle_variation=0.36, azimuth_variation=0.70,
        bend=0.42, bend_variation=0.35, attachment_jitter=0.37,
    )
    shoots = AxisLevel(
        7, 0.38 * height, 0.0042, 0.00083, radius_parent_ratio=0.56,
        first=0.34, last=0.98, length_shape="rounded", tip_scale=0.47,
        angle=1.02, angle_variation=0.43, azimuth_variation=0.68,
        bend=0.25, bend_variation=0.31, leaf_internode=0.036,
        leaf_first=0.70, leaf_last=0.99, leaf_sky_alignment=0.46, arrangement="decussate",
    )
    tips = AxisLevel(
        4, 0.24 * height, 0.0019, 0.00033, radius_parent_ratio=0.65,
        first=0.36, last=0.98, tip_scale=0.45, attachment_jitter=0.44,
        angle=0.89, angle_tip=0.52, angle_variation=0.37, azimuth_variation=0.75,
        bend=0.17, bend_variation=0.34, leaf_internode=0.027,
        leaf_first=0.37, leaf_last=0.98, leaf_sky_alignment=0.58, arrangement="decussate",
    )
    leaf = Blade(
        length=(0.052, 0.061, 0.066, 0.072)[form], width=(0.034, 0.041, 0.047, 0.050)[form],
        petiole=0.004, widest=0.58, bend=0.24, fold=0.10, lobes=0,
    )
    return PlantPlan(15408 + 193 * form, (stem, limbs, shoots, tips), (leaf,))


@cache
def ridge_shrub(form, detailed):
    return shrub_mesh(
        ridge_plan(form), BARK, FOLIAGE, 9, leaf_group=0 if detailed else 4,
        wood_orders=4 if detailed else 2, split_leaf_normals=True,
    )
