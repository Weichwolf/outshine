"""Dense coastal rosemary with narrow, revolute leaves in fours."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:214586"
PROFILE = "westringia-dampieri-1"
FOLIAGE = "Westringia dampieri foliage"
MATERIALS = {
    FOLIAGE: PlantMaterial(
        (0.109, 0.151, 0.079), 0.83, transmission=0.12, backface=(0.246, 0.285, 0.200),
    ),
}


@cache
def coastal_rosemary(form, lod):
    size = (0.84, 1.06, 0.92, 1.13)[form]
    stem = AxisLevel(1, 0.125 * size, 0.009, 0.0037, bend=0.23)
    limbs = AxisLevel(
        12, 0.41 * size, 0.0051, 0.0015, radius_parent_ratio=0.72,
        first=0.03, last=0.91, angle=1.31, angle_tip=0.90,
        angle_variation=0.30, upward_bias=0.31, bend=0.38,
        length_shape="rounded", tip_scale=0.58,
    )
    twigs = AxisLevel(
        12, 0.19 * size, 0.0018, 0.00034, radius_parent_ratio=0.74,
        first=0.2, last=0.94, angle=1.0, angle_tip=0.64, angle_variation=0.33,
        length_shape="rounded", tip_scale=0.62, leaf_internode=0.0062,
        arrangement="whorled", leaf_whorl=4, leaf_angle=0.96, leaf_sky_alignment=0.26,
    )
    leaf = Blade(
        length=(0.018, 0.022, 0.015, 0.021)[form], width=0.0021,
        widest=0.46, lobes=0, bend=0.19, fold=-0.24, petiole=0.0004,
    )
    return shrub_product(PlantPlan(132674 + form, (stem, limbs, twigs), (leaf,)),
                         FOLIAGE, lod == 2, leaf_group=(83, 27, 0)[lod])[0]
