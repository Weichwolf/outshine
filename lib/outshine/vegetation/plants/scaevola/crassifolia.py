"""Broad-leaved fanflower with dense, low, succulent foliage."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2589521"
PROFILE = "scaevola-crassifolia-1"
FOLIAGE = "Scaevola crassifolia foliage"
MATERIALS = {
    FOLIAGE: PlantMaterial(
        (0.074, 0.171, 0.061), 0.63, transmission=0.12, backface=(0.123, 0.210, 0.092),
    ),
}


@cache
def thickleaf_fanflower(form, lod):
    size = (0.79, 1.04, 0.90, 1.12)[form]
    stem = AxisLevel(1, 0.085 * size, 0.012, 0.004, bend=0.21)
    limbs = AxisLevel(
        10, 0.48 * size, 0.0061, 0.0014, radius_parent_ratio=0.78,
        first=0.07, last=0.95, angle=1.32, angle_tip=0.89,
        angle_variation=0.24, bend=0.29, upward_bias=0.23,
        length_shape="rounded", tip_scale=0.63,
    )
    shoots = AxisLevel(
        11, 0.20 * size, 0.0025, 0.00048, radius_parent_ratio=0.76,
        first=0.22, last=0.94, angle=1.1, angle_tip=0.65,
        angle_variation=0.30, upward_bias=0.29, bend=0.24,
        leaf_first=0.13, leaf_internode=0.014, leaf_sky_alignment=0.47,
    )
    leaf = Blade(
        length=(0.032, 0.041, 0.036, 0.049)[form],
        width=(0.017, 0.025, 0.019, 0.026)[form],
        widest=0.69, lobes=6, lobe_depth=0.16, fold=0.15, petiole=0.004,
    )
    return shrub_product(PlantPlan(602803 + form, (stem, limbs, shoots), (leaf,)),
                         FOLIAGE, lod == 2, leaf_group=(45, 16, 0)[lod])[0]
