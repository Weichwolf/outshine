"""Low, spreading sea heath with minute opposite foliage."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import shrub_product

TAXON_ID = "outshine:taxon:wcvp:2814256"
PROFILE = "frankenia-pauciflora-1"
FOLIAGE = "Frankenia pauciflora foliage"
MATERIALS = {
    FOLIAGE: PlantMaterial(
        (0.115, 0.154, 0.092), 0.88, transmission=0.07, backface=(0.182, 0.215, 0.149),
    ),
}


@cache
def sea_heath(form, lod):
    size = (0.82, 1.17, 0.91, 1.04)[form]
    stem = AxisLevel(1, 0.036 * size, 0.0046, 0.002, bend=0.16)
    runners = AxisLevel(
        11, 0.27 * size, 0.0025, 0.00085, radius_parent_ratio=0.72,
        first=0.07, last=0.95, angle=1.41, angle_tip=1.26, angle_variation=0.09,
        upward_bias=0.21, length_shape="rounded", tip_scale=0.63,
    )
    tips = AxisLevel(
        11, 0.12 * size, 0.001, 0.00019, radius_parent_ratio=0.76,
        first=0.13, last=0.97, angle=0.97, angle_tip=0.62, angle_variation=0.28,
        upward_bias=0.28, leaf_internode=0.005,
        arrangement="opposite", leaf_angle=1.18, leaf_sky_alignment=0.39,
    )
    leaf = Blade(
        length=(0.0075, 0.010, 0.0087, 0.011)[form], width=0.002,
        widest=0.55, lobes=0, fold=-0.16, petiole=0.00038,
    )
    return shrub_product(PlantPlan(483391 + form, (stem, runners, tips), (leaf,)),
                         FOLIAGE, lod == 2, leaf_group=(58, 20, 0)[lod])[0]
