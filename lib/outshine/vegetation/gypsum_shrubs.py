"""Skunkbush sumac, frosted mint and fourwing saltbush growth forms."""

from functools import cache

import numpy as np

from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh


def coarse_blade(blade):
    side = np.array([0, -1, 0, 1])
    vertices, *_ = blade.evaluate([0, 0.55, 1, 0.55], side, np.where(side < 0, -1, 1))
    return {"vertices": vertices, "faces": np.array(((0, 3, 1), (3, 2, 1)))}


def trifoliate(leaf):
    points = [leaf["vertices"] + [0, 0.005, 0]]
    for angle in (-0.95, 0.95):
        c, s = np.cos(angle), np.sin(angle)
        rotation = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
        points.append(0.63 * leaf["vertices"] @ rotation)
    return {
        "vertices": np.concatenate(points),
        "faces": np.concatenate([leaf["faces"] + i * len(points[0]) for i in range(3)]),
    }


def shrub_product(plan, foliage, detailed, *, compound=False):
    segments = 3 if detailed else 2
    blade = plan.blades[0]
    leaf = blade.mesh(segments) if detailed else coarse_blade(blade)
    mesh, radius = shrub_mesh(
        plan,
        "dune shrub wood",
        foliage,
        segments,
        leaf_mesh=trifoliate(leaf) if compound else leaf,
    )
    return {
        name: (vertices.astype(np.float32), faces.astype(np.int32))
        for name, (vertices, faces) in mesh.items()
    }, radius


@cache
def skunkbush(variant, detailed):
    growth = (0.86, 1.0, 0.73, 1.18)[variant]
    base = AxisLevel(1, 0.20 * growth, 0.036, 0.016, bend=0.24)
    limbs = AxisLevel(
        9,
        1.08 * growth,
        0.015,
        0.0036,
        radius_parent_ratio=0.75,
        first=0.08,
        last=0.82,
        angle=(1.23, 1.40, 1.11, 1.16)[variant],
        angle_tip=0.66,
        azimuth_variation=0.42,
        bend=0.41,
        upward_bias=0.16,
        length_shape="rounded",
        tip_scale=0.60,
        leaf_internode=0.088 if detailed else 0.13,
        leaf_first=0.54,
        leaf_sky_alignment=0.49,
    )
    shoots = AxisLevel(
        12 if detailed else 7,
        0.37 * growth,
        0.0041,
        0.00078,
        radius_parent_ratio=0.74,
        first=0.32,
        last=0.97,
        angle=0.93,
        bend=0.29,
        upward_bias=0.21,
        leaf_internode=0.023 if detailed else 0.057,
        leaf_first=0.27,
        leaf_sky_alignment=0.48,
        arrangement="spiral",
    )
    leaves = Blade(
        length=0.038 if detailed else 0.054,
        width=0.025 if detailed else 0.038,
        widest=0.73,
        lobes=3,
        lobe_depth=0.22,
        fold=0.19,
        petiole=0.006,
    )
    plan = PlantPlan(15692 + 313 * variant, (base, limbs, shoots), (leaves,))
    return shrub_product(plan, "skunkbush leaves", detailed, compound=True)


@cache
def frosted_mint(variant, detailed):
    growth = (0.74, 0.91, 1.05, 1.19)[variant]
    base = AxisLevel(1, 0.16 * growth, 0.019, 0.0085, bend=0.19)
    limbs = AxisLevel(
        11,
        0.46 * growth,
        0.0072,
        0.0018,
        radius_parent_ratio=0.75,
        angle=0.66,
        angle_tip=0.40,
        first=0.19,
        last=0.91,
        bend=0.14,
        azimuth_variation=0.40,
        upward_bias=0.26,
        length_shape="rounded",
        tip_scale=0.67,
    )
    shoots = AxisLevel(
        10 if detailed else 6,
        0.21 * growth,
        0.0018,
        0.00043,
        radius_parent_ratio=0.74,
        first=0.28,
        last=0.98,
        angle=0.70,
        bend=0.18,
        upward_bias=0.29,
        leaf_internode=0.018 if detailed else 0.032,
        leaf_first=0.31,
        leaf_sky_alignment=0.41,
        arrangement="opposite",
    )
    leaves = Blade(
        length=0.024 if detailed else 0.040,
        width=0.0068 if detailed else 0.012,
        lobes=0,
        fold=0.15,
        petiole=0.0012,
    )
    plan = PlantPlan(31966 + 149 * variant, (base, limbs, shoots), (leaves,))
    return shrub_product(plan, "frosted mint leaves", detailed)


@cache
def fourwing_saltbush(variant, detailed):
    growth = (0.73, 0.96, 1.25, 1.04)[variant]
    base = AxisLevel(1, 0.24 * growth, 0.033, 0.013, bend=0.24)
    limbs = AxisLevel(
        10,
        0.92 * growth,
        0.013,
        0.003,
        radius_parent_ratio=0.75,
        first=0.12,
        last=0.89,
        angle=(0.93, 1.02, 0.83, 1.15)[variant],
        angle_tip=0.46,
        azimuth_variation=0.37,
        bend=0.26,
        upward_bias=0.27,
        length_shape="rounded",
        tip_scale=0.65,
    )
    shoots = AxisLevel(
        15 if detailed else 8,
        0.33 * growth,
        0.0037,
        0.00059,
        radius_parent_ratio=0.73,
        first=0.26,
        last=0.95,
        angle=0.91,
        bend=0.21,
        upward_bias=0.31,
        leaf_internode=0.023 if detailed else 0.045,
        leaf_first=0.30,
        leaf_sky_alignment=0.36,
        arrangement="spiral",
    )
    leaves = Blade(
        length=0.038 if detailed else 0.060,
        width=0.0070 if detailed else 0.0150,
        widest=0.63,
        lobes=0,
        fold=0.15,
        petiole=0.0019,
    )
    plan = PlantPlan(81023 + 197 * variant, (base, limbs, shoots), (leaves,))
    return shrub_product(plan, "saltbush leaves", detailed)
