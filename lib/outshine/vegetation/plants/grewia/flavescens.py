"""Low, spreading shoots and rough alternate leaves of Grewia flavescens."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2833067"
PROFILE = "grewia-flavescens-1"
WOOD = "grewia flavescens wood"
LEAVES = "grewia flavescens leaves"
MATERIALS = {
    WOOD: PlantMaterial((0.138, 0.105, 0.070), 0.87),
    LEAVES: PlantMaterial((0.123, 0.197, 0.060), 0.77, transmission=0.29),
}


@cache
def crown(variant, detailed, sparse):
    vigor = (0.92, 1.0, 1.16, 1.06, 0.83)[variant]
    base = AxisLevel(
        branches=1, length=0.21, base_radius=0.023, tip_radius=0.008, bend=0.22
    )
    stems = AxisLevel(
        branches=9,
        length=0.86 * vigor,
        base_radius=0.012,
        tip_radius=0.0019,
        radius_parent_ratio=0.67,
        first=0.04,
        last=0.68,
        tip_scale=0.61,
        angle=1.20,
        angle_tip=0.73,
        angle_variation=0.31,
        azimuth_variation=0.58,
        bend=0.37,
        upward_bias=0.20,
        length_shape="rounded",
    )
    shoots = AxisLevel(
        branches=11 if detailed else 7,
        length=0.33 * vigor,
        base_radius=0.0020,
        tip_radius=0.00053,
        radius_parent_ratio=0.49,
        first=0.21,
        last=0.98,
        angle=0.91,
        angle_variation=0.28,
        bend=0.22,
        length_shape="rounded",
        leaf_internode=(0.032 if detailed else 0.075) * (1.62 if sparse else 1),
        leaf_first=0.28,
        leaf_last=0.98,
        leaf_sky_alignment=0.50,
        arrangement="distichous",
    )
    leaf = Blade(
        length=0.061 if detailed else 0.101,
        width=0.036 if detailed else 0.060,
        widest=0.64,
        lobes=6 if detailed else 0,
        lobe_depth=0.067,
        fold=0.16,
        petiole=0.004,
    )
    plan = PlantPlan(31063 + 311 * variant, (base, stems, shoots), (leaf,))
    return shrub_mesh(
        plan, WOOD, LEAVES, 3 if detailed else 2, wood_orders=3 if detailed else 2
    )
