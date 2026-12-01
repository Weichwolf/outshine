"""Evergreen leatherleaf with upright leafy sprays on peat."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2715460"
SPECIES = "leatherleaf"
FOLIAGE = "leatherleaf foliage"
AUTUMN = "leatherleaf bronze foliage"
BARK = "leatherleaf stem"
LEAF_LENGTH_M = 0.032
MATERIALS = {
    BARK: PlantMaterial((0.141, 0.075, 0.039), 0.89),
    FOLIAGE: PlantMaterial(
        (0.102, 0.147, 0.041), 0.62, transmission=0.14, backface=(0.168, 0.136, 0.059),
    ),
    AUTUMN: PlantMaterial(
        (0.134, 0.076, 0.034), 0.68, transmission=0.12, backface=(0.154, 0.096, 0.045),
    ),
}


@cache
def geometry(form, leaf_group):
    size = (0.81, 1.15)[form]
    base = AxisLevel(1, 0.13 * size, 0.007, 0.003, bend=0.32)
    stems = AxisLevel(
        12, 0.43 * size, 0.0036, 0.001, first=0.08, last=0.98,
        radius_parent_ratio=0.70, length_shape="rounded", tip_scale=0.67,
        angle=1.30, angle_tip=0.77, angle_variation=0.33, azimuth_variation=0.82,
        bend=0.52, upward_bias=0.31, leaf_first=0.24, leaf_internode=0.029,
    )
    shoots = AxisLevel(
        5, 0.166 * size, 0.0015, 0.00034, first=0.29, last=0.92, tip_scale=0.72,
        radius_parent_ratio=0.57, angle=0.79, angle_tip=0.55, angle_variation=0.29,
        azimuth_variation=1.21, bend=0.20, upward_bias=0.29,
        leaf_first=0.14, leaf_internode=0.017, leaf_sky_alignment=0.57,
    )
    blade = Blade(length=LEAF_LENGTH_M, width=0.011, petiole=0.002, fold=0.13, lobes=0)
    plan = PlantPlan(85371 + 193 * form, (base, stems, shoots), (blade,))
    parts, radius = shrub_mesh(
        plan, BARK, FOLIAGE, 3, leaf_group=leaf_group,
        wood_orders={0: 3, 28: 1, 96: 0}[leaf_group],
    )
    return {
        name: (vertices.astype(np.float32), faces.astype(np.int32))
        for name, (vertices, faces) in parts.items()
    }, radius
