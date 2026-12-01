"""The close, pale winter foliage of Lavandula pedunculata."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:109059"

MATERIALS = {
    "lavender wood": PlantMaterial((0.118, 0.092, 0.068), 0.92),
    "lavender winter leaves": PlantMaterial(
        (0.153, 0.172, 0.11), 0.92,
        transmission=0.14,
        detail="leaf",
    ),
}


@cache
def geometry(form, detailed):
    growth = (0.87, 1.0, 0.94, 1.09)[form]
    root = AxisLevel(1, 0.076, 0.013, 0.003, bend=0.21)
    branches = AxisLevel(
        (16, 19, 18, 20)[form],
        0.39 * growth,
        0.0044,
        0.0009,
        radius_parent_ratio=0.63,
        first=0.12,
        last=0.90,
        angle=(1.34, 1.17, 1.38, 1.21)[form],
        angle_tip=0.77,
        attachment_jitter=0.41,
        azimuth_variation=0.70,
        bend=0.39,
        upward_bias=0.19,
        length_shape="rounded",
        tip_scale=0.61,
        arrangement="decussate",
        leaf_first=0.50,
        leaf_internode=0.019,
    )
    shoots = AxisLevel(
        8,
        0.17 * growth,
        0.0021,
        0.00042,
        radius_parent_ratio=0.68,
        first=0.18,
        last=0.96,
        angle=0.68,
        angle_tip=0.36,
        angle_variation=0.22,
        arrangement="decussate",
        bend=0.31,
        leaf_first=0.36,
        leaf_internode=0.010,
        leaf_sky_alignment=0.40,
    )
    spur_shoots = AxisLevel(
        4,
        0.057,
        0.00083,
        0.00019,
        radius_parent_ratio=0.65,
        first=0.40,
        last=0.95,
        angle=0.76,
        bend=0.31,
        arrangement="decussate",
        leaf_internode=0.0045,
        leaf_sky_alignment=0.37,
    )
    blade = Blade(
        length=(0.0105, 0.0118, 0.0096, 0.0114)[form],
        width=0.0023,
        lobes=0,
        petiole=0,
        widest=0.49,
        fold=0.19,
        bend=0.26,
    )
    plan = PlantPlan(
        31639 + 613 * form, (root, branches, shoots, spur_shoots), (blade,)
    )
    return shrub_mesh(
        plan,
        "lavender wood",
        "lavender winter leaves",
        2,
        leaf_group=12 if detailed else 128,
        leaf_area_ratio=6.2,
    )
