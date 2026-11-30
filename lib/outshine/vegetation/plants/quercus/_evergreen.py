"""Branching architecture shared by the spreading evergreen oaks."""

from outshine.vegetation import AxisLevel, PlantPlan


def spreading_oak(seed, dimensions, blade, *, upright):
    height, radius, spread = dimensions
    stem = AxisLevel(1, height, radius, 0.031, bend=0.27, bend_variation=0.12)
    limbs = AxisLevel(
        7,
        spread,
        0.21,
        0.010,
        radius_parent_ratio=0.82,
        first=0.31,
        last=0.88,
        attachment_jitter=0.47,
        angle=1.29 - upright,
        angle_tip=1.08 - upright,
        angle_variation=0.22,
        azimuth_variation=0.67,
        bend=0.39,
        bend_variation=0.29,
        tip_scale=0.51,
        upward_bias=0.12,
        length_shape="rounded",
    )
    branches = AxisLevel(
        10,
        spread * 0.32,
        0.023,
        0.0021,
        radius_parent_ratio=0.63,
        first=0.28,
        last=0.98,
        attachment_jitter=0.44,
        angle=1.24,
        angle_tip=0.70,
        angle_variation=0.38,
        azimuth_variation=0.76,
        bend=0.53,
        bend_variation=0.31,
        tip_scale=0.57,
        upward_bias=0.37,
        length_shape="rounded",
    )
    twigs = AxisLevel(
        7,
        spread * 0.132,
        0.0051,
        0.0007,
        radius_parent_ratio=0.57,
        first=0.23,
        last=0.99,
        attachment_jitter=0.47,
        angle=1.10,
        angle_tip=0.71,
        angle_variation=0.43,
        azimuth_variation=0.80,
        bend=0.46,
        bend_variation=0.30,
        tip_scale=0.64,
        upward_bias=0.31,
        length_shape="rounded",
        leaf_internode=0.021,
        leaf_first=0.37,
        leaf_sky_alignment=0.68,
    )
    shoots = AxisLevel(
        4,
        spread * 0.052,
        0.0021,
        0.00035,
        radius_parent_ratio=0.62,
        first=0.43,
        last=0.98,
        angle=1.09,
        angle_tip=0.59,
        angle_variation=0.26,
        azimuth_variation=0.73,
        bend=0.31,
        bend_variation=0.22,
        tip_scale=0.65,
        upward_bias=0.25,
        leaf_internode=0.013,
        leaf_sky_alignment=0.63,
    )
    return PlantPlan(seed, (stem, limbs, branches, twigs, shoots), (blade,))
