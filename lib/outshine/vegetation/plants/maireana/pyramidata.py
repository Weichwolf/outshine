"""Black bluebush with open woody branches and very small, mealy leaves."""

from functools import cache

import numpy as np

from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plants._low_shrubs import coarse_blade
from outshine.vegetation.woodland_leaves import leaf_area_centre
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:2372754"
FOLIAGE = "Maireana pyramidata foliage"


def bluebush_plan(variant):
    growth = (0.76, 0.94, 1.19, 1.04)[variant]
    trunk = AxisLevel(1, 0.14 * growth, 0.020, 0.007, bend=0.28)
    branches = AxisLevel(
        12,
        0.77 * growth,
        0.009,
        0.0021,
        radius_parent_ratio=0.88,
        first=0.10,
        last=0.94,
        angle=(1.17, 1.08, 0.98, 1.30)[variant],
        angle_tip=0.53,
        bend=0.38,
        upward_bias=0.17,
        azimuth_variation=0.41,
        length_shape="rounded",
        tip_scale=0.62,
    )
    sprays = AxisLevel(
        15,
        0.235 * growth,
        0.0017,
        0.00038,
        radius_parent_ratio=0.75,
        first=0.22,
        last=0.96,
        angle=1.02,
        bend=0.16,
        upward_bias=0.25,
    )
    branchlets = AxisLevel(
        20,
        0.076 * growth,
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
        leaf_internode=0.0034,
        leaf_first=0.25,
        leaf_sky_alignment=0.29,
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
    for group in (288, 0):
        mesh, radius = shrub_mesh(
            plan,
            "dune shrub wood",
            FOLIAGE,
            leaf_mesh=leaf,
            leaf_group=group,
            leaf_area_ratio=leaf_area_ratio,
            wood_orders=2,
            leaf_parent_levels=2,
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
