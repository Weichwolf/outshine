"""Branch and leaf generator for small woody plants of Sonoran uplands."""

from functools import cache

from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_shrubs import shrub_mesh


@cache
def xeric_shrub(name, variant, detailed, *, tree):
    form = (0.84, 1.04, 1.15, 1.22, 0.94)[variant]
    stem = AxisLevel(
        branches=1,
        length=(1.22 if tree else 0.21) * form,
        base_radius=0.093 if tree else 0.022,
        tip_radius=0.023 if tree else 0.007,
        bend=0.22 + 0.045 * variant,
        bend_variation=0.15,
    )
    limbs = AxisLevel(
        branches=7 if tree else 10,
        length=(1.93 if tree else 0.55) * form,
        base_radius=0.053 if tree else 0.0092,
        tip_radius=0.004 if tree else 0.0017,
        radius_parent_ratio=0.68,
        first=0.23 if tree else 0.08,
        last=0.92,
        tip_scale=0.52,
        angle=1.09 if tree else 1.13,
        angle_tip=0.47,
        azimuth_variation=0.49,
        angle_variation=0.28,
        bend=0.24,
        upward_bias=0.28,
        length_shape="rounded",
    )
    twigs = AxisLevel(
        branches=(12 if tree else 13) if detailed else (7 if tree else 8),
        length=(0.74 if tree else 0.31) * form,
        base_radius=0.0061 if tree else 0.0020,
        tip_radius=0.0007,
        radius_parent_ratio=0.59,
        first=0.39,
        last=0.97,
        angle=0.98,
        angle_variation=0.23,
        bend=0.18,
        leaf_internode=(0.019 if tree else 0.021)
        if detailed
        else (0.047 if tree else 0.042),
        leaf_first=0.34 if tree else 0.25,
        leaf_last=0.94,
        leaf_sky_alignment=0.42,
        arrangement="opposite" if tree else "distichous",
    )
    leaf = Blade(
        length=(0.024 if tree else 0.039) * (1 if detailed else 1.95),
        width=(0.0096 if tree else 0.028) * (1 if detailed else 1.85),
        widest=0.53 if tree else 0.32,
        lobes=0 if tree or not detailed else 3,
        lobe_depth=0.13,
        fold=0.23,
        petiole=0.003,
    )
    plan = PlantPlan(98127 + 124 * tree + 37 * variant, (stem, limbs, twigs), (leaf,))
    return shrub_mesh(plan, f"{name} wood", f"{name} leaves", 2)
