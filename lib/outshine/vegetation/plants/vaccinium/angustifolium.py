"""Lowbush blueberry shoots with alternate, narrow deciduous leaves."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2458810"
BARK = "Vaccinium angustifolium shoots"
FOLIAGE = "Vaccinium angustifolium leaves"
MATERIALS = {
    BARK: PlantMaterial((0.143, 0.083, 0.053), 0.86),
    FOLIAGE: PlantMaterial(
        (0.075, 0.153, 0.036), 0.66, transmission=0.24, backface=(0.146, 0.222, 0.089),
    ),
}


@cache
def geometry(form, lod, leaf_on):
    size = (0.82, 0.93, 1.04, 1.14)[form]
    stem = AxisLevel(1, 0.052 * size, 0.0042, 0.0023, bend=0.17)
    shoots = AxisLevel(
        10, 0.26 * size, 0.0018, 0.00042, radius_parent_ratio=0.72,
        first=0.1, last=0.96, angle=0.93, angle_tip=0.57, angle_variation=0.24,
        upward_bias=0.26, bend=0.29, length_shape="rounded",
        leaf_internode=0.028, leaf_angle=1.12, arrangement="spiral",
    )
    twigs = AxisLevel(
        5, 0.112 * size, 0.00072, 0.00019, radius_parent_ratio=0.76,
        first=0.18, last=0.88, angle=0.89, angle_tip=0.47, angle_variation=0.23,
        upward_bias=0.21, bend=0.21, length_shape="rounded",
        leaf_internode=0.018, leaf_angle=1.1, arrangement="spiral",
    )
    leaf = Blade(
        length=(0.020, 0.029, 0.024, 0.032)[form], width=(0.008, 0.011, 0.010, 0.012)[form],
        lobes=0, widest=0.52, fold=0.13, petiole=0.0014,
    )
    plan = PlantPlan(349210 + form, (stem, shoots, twigs), (leaf,))
    meshes, _ = shrub_mesh(plan, BARK, FOLIAGE, 3, leaf_group=(24, 8, 0)[lod], wood_orders=3)
    # Lowbush blueberry spreads laterally from its rhizomes.
    return {
        name: (vertices * (1.76, 1.76, 1), faces)
        for name, (vertices, faces) in meshes.items() if leaf_on or name == BARK
    }
