"""Black bluebush with spreading shoots and very small, mealy leaves."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import coarse_blade
from outshine.vegetation.woodland_leaves import leaf_area_centre
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2372754"
FOLIAGE = "Maireana pyramidata foliage"

MATERIALS = {
    FOLIAGE: PlantMaterial((0.154, 0.197, 0.168), 0.89, transmission=0.12),
}


def bluebush_plan(variant):
    growth = (0.76, 0.94, 1.19, 1.04)[variant]
    trunk = AxisLevel(1, 0.097 * growth, 0.016, 0.005, bend=0.33)
    branches = AxisLevel(
        14,
        0.69 * growth,
        0.007,
        0.0015,
        radius_parent_ratio=0.88,
        first=0.06,
        last=0.93,
        attachment_jitter=0.41,
        angle=(1.27, 1.12, 1.06, 1.39)[variant],
        angle_tip=0.61,
        angle_variation=0.31,
        bend=0.49,
        bend_variation=0.24,
        upward_bias=0.17,
        azimuth_variation=0.63,
        length_shape="rounded",
        tip_scale=0.62,
    )
    sprays = AxisLevel(
        16,
        0.208 * growth,
        0.0017,
        0.00038,
        radius_parent_ratio=0.75,
        first=0.16,
        last=0.97,
        angle=1.19,
        bend=0.29,
        attachment_jitter=0.36,
        azimuth_variation=0.46,
        length_shape="rounded",
        tip_scale=0.58,
        upward_bias=0.29,
        leaf_internode=0.006,
        leaf_first=0.57,
        leaf_sky_alignment=0.24,
    )
    branchlets = AxisLevel(
        22,
        0.077 * growth,
        0.00054,
        0.00014,
        radius_parent_ratio=0.69,
        first=0.22,
        last=0.91,
        angle=1.04,
        angle_tip=0.75,
        bend=0.17,
        upward_bias=0.19,
        azimuth_variation=0.29,
        length_shape="rounded",
        tip_scale=0.71,
        leaf_internode=0.00365,
        leaf_first=0.13,
        leaf_sky_alignment=0.13,
        arrangement="spiral",
    )
    blade = Blade(
        length=0.0057,
        width=0.0019,
        widest=0.58,
        lobes=0,
        bend=0.28,
        petiole=0.00045,
    )
    return PlantPlan(
        37231 + 229 * variant, (trunk, branches, sprays, branchlets), (blade,)
    )


@cache
def bluebush_meshes(variant):
    plan = bluebush_plan(variant)
    blade = plan.blades[0]
    leaf = coarse_blade(blade)
    area, _ = leaf_area_centre(leaf["vertices"], leaf["faces"])
    leaf_area_ratio = area / blade.area()
    result = []
    for group in (640, 0):
        mesh, radius = shrub_mesh(
            plan,
            "dune shrub wood",
            FOLIAGE,
            leaf_mesh=leaf,
            leaf_group=group,
            leaf_area_ratio=leaf_area_ratio,
            wood_orders=3,
            leaf_parent_levels=2,
            split_leaf_normals=True,
        )
        result.append(
            (
                {
                    name: (vertices.astype(np.float32), faces.astype(np.int32))
                    for name, (vertices, faces) in mesh.items()
                },
                radius,
            )
        )
    return tuple(result)


def black_bluebush(variant, detailed):
    return bluebush_meshes(variant)[int(detailed)]
