"""Twig geometry shared by coastal conifer recipes."""

import numpy as np

from outshine.vegetation import AxisLevel, NeedledPlant, NeedlePattern, PlantPlan
from outshine.vegetation.curve_frame import arc_frame


def conifer_plan(
    seed,
    stem,
    branches,
    needle,
    *,
    spacing,
    spread,
    flattened=False,
    twig_upward_bias=0.0,
    twig_start=0.25,
    twig_shape="taper",
    twig_angle=1.02,
    twig_bend=0.17,
    twig_arrangement="spiral",
    twig_length_scales=(),
    shoots=None,
):
    twigs = AxisLevel(
        11,
        spread,
        0.009,
        0.0012,
        first=twig_start,
        last=0.97,
        tip_scale=0.31,
        length_shape=twig_shape,
        radius_parent_ratio=0.48,
        attachment_jitter=0.34,
        azimuth_variation=0.75,
        branch_arrangement=twig_arrangement,
        length_scales=twig_length_scales,
        upward_bias=twig_upward_bias,
        angle=twig_angle,
        angle_tip=0.56,
        bend=twig_bend,
    )
    if shoots is None:
        shoots = AxisLevel(
            4,
            0.18,
            0.002,
            0.00041,
            first=0.28,
            last=0.94,
            tip_scale=0.40,
            radius_parent_ratio=0.44,
            attachment_jitter=0.32,
            azimuth_variation=0.68,
            angle=0.91,
            angle_tip=0.52,
            bend=0.12,
        )
    pattern = NeedlePattern(spacing=spacing, group_size=4 if flattened else 1)
    wood = PlantPlan(seed, (stem, branches, twigs, shoots), ())
    return NeedledPlant(wood, (None, None, pattern, pattern), (needle,))


def vertical_height(plant):
    axis = plant.wood.axis(())
    end, *_ = arc_frame(axis.length, axis.bend, 0, 1)
    return axis.origin[2] + axis.frame[2] @ end


def crown_distance(plan, scale, horizontal_m, eye_above_root_m, *, width_scale=1.0):
    branches = plan.wood.levels[1]
    height = vertical_height(plan) * scale
    canopy_gap = np.maximum(
        np.maximum(branches.first * height - eye_above_root_m, eye_above_root_m - height), 0,
    )
    radius = branches.length * scale * width_scale
    return np.hypot(np.maximum(0, horizontal_m - radius), canopy_gap)


def foliage_step(plan, scale, horizontal_m, eye_above_root_m, focal_pixels, *, width):
    distance = crown_distance(plan, scale, horizontal_m, eye_above_root_m)
    pixels = width * scale * focal_pixels / max(1, distance)
    if pixels >= 6:
        return 4
    return 16 if pixels >= 1.7 else 32
