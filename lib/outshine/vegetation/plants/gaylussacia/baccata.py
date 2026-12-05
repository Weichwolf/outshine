"""Black huckleberry with spreading stems and wider alternate leaves."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2818325"
BARK = "Gaylussacia baccata shoots"
FOLIAGE = "Gaylussacia baccata leaves"
MATERIALS = {
    BARK: PlantMaterial((0.128, 0.069, 0.041), 0.88),
    FOLIAGE: PlantMaterial(
        (0.103, 0.166, 0.046), 0.72, transmission=0.20, backface=(0.182, 0.231, 0.087),
    ),
}


@cache
def geometry(form, lod, leaf_on):
    size = (0.79, 1.02, 0.90, 1.12)[form]
    stem = AxisLevel(1, 0.082 * size, 0.0057, 0.0035, bend=0.23)
    canes = AxisLevel(
        9, 0.35 * size, 0.0029, 0.00063, radius_parent_ratio=0.72,
        first=0.12, last=0.92, angle=1.04, angle_tip=0.49, angle_variation=0.30,
        upward_bias=0.25, bend=0.32, length_shape="rounded",
        leaf_internode=0.037, leaf_angle=1.2, arrangement="spiral",
    )
    shoots = AxisLevel(
        6, 0.145 * size, 0.00116, 0.00026, radius_parent_ratio=0.76,
        first=0.20, last=0.93, angle=1.04, angle_tip=0.47, angle_variation=0.27,
        upward_bias=0.18, bend=0.23, length_shape="rounded",
        leaf_internode=0.024, leaf_angle=1.12, arrangement="spiral",
    )
    leaf = Blade(
        length=(0.037, 0.046, 0.049, 0.056)[form], width=(0.016, 0.020, 0.022, 0.024)[form],
        lobes=0, widest=0.59, fold=0.13, petiole=0.0024,
    )
    plan = PlantPlan(189930 + form, (stem, canes, shoots), (leaf,))
    meshes, _ = shrub_mesh(plan, BARK, FOLIAGE, 3, leaf_group=(24, 8, 0)[lod], wood_orders=3)
    return {
        name: (vertices * (1.49, 1.49, 1), faces)
        for name, (vertices, faces) in meshes.items() if leaf_on or name == BARK
    }
