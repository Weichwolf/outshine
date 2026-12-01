"""Low spreading Purshia tridentata with short, three-toothed blades."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh

BITTERBRUSH_TAXON = "outshine:taxon:wcvp:2962482"
BITTERBRUSH_PROFILE = "antelope-bitterbrush-1"
WOOD = "bitterbrush wood"
LEAVES = "bitterbrush leaves"

MATERIALS = {
    WOOD: PlantMaterial((0.156, 0.121, 0.096), 0.92),
    LEAVES: PlantMaterial(
        (0.119, 0.163, 0.086), 0.84,
        transmission=0.17,
        backface=(0.225, 0.252, 0.196),
        detail="leaf",
    ),
}


def bitterbrush_blade(length, width):
    outline = np.array(
        ((0, 0), (0.41, 0.57), (0.51, 0.84), (0.24, 0.76), (0, 1),
         (-0.25, 0.77), (-0.51, 0.84), (-0.40, 0.57))
    )
    xy = np.vstack((outline, [0, 0.51])) * [width, length]
    z = 0.065 * width - 0.21 * abs(xy[:, 0])
    rim = np.arange(len(outline), dtype=np.int32)
    return {
        "vertices": np.column_stack((xy, z)),
        "faces": np.column_stack((np.full_like(rim, len(outline)), rim, np.roll(rim, -1))),
    }


@cache
def bitterbrush(variant, detailed):
    stem = AxisLevel(
        branches=1, length=(0.13, 0.20, 0.23, 0.28)[variant],
        base_radius=0.031, tip_radius=0.013, bend=0.28,
    )
    limbs = AxisLevel(
        branches=11, length=(0.53, 0.80, 0.93, 1.16)[variant],
        base_radius=0.012, tip_radius=0.0025, radius_parent_ratio=0.62,
        first=0.11, last=0.92, angle=(1.26, 1.02, 1.15, 0.86)[variant],
        angle_tip=0.67, azimuth_variation=0.51, bend=0.28,
        length_shape="rounded", tip_scale=0.62,
    )
    shoots = AxisLevel(
        branches=20 if detailed else 14, length=(0.19, 0.23, 0.25, 0.28)[variant],
        base_radius=0.0025, tip_radius=0.00058, radius_parent_ratio=0.60,
        first=0.22, last=0.98, angle=1.03, bend=0.27,
        leaf_internode=0.005 if detailed else 0.012, leaf_angle=0.82,
        leaf_first=0.16, leaf_last=0.97, leaf_sky_alignment=0.37,
    )
    length = 0.016 if detailed else 0.026
    width = 0.008 if detailed else 0.012
    blade = Blade(length=length, width=width, widest=0.72)
    plan = PlantPlan(0x227C + 277 * variant, (stem, limbs, shoots), (blade,))
    meshes, radius = shrub_mesh(plan, WOOD, LEAVES, leaf_mesh=bitterbrush_blade(length, width))
    return {
        name: (v.astype(np.float32), f.astype(np.int32))
        for name, (v, f) in meshes.items()
    }, radius
