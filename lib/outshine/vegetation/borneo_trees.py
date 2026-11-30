"""Layered evergreen broadleaf forms for Borneo's lowland rain forests."""

import numpy as np

from .blade_surface import Blade
from .plant_levels import AxisLevel
from .plant_plan import PlantPlan

BORNEO_TREE = "borneo broadleaf"
BORNEO_HEIGHTS = (7.1, 10.2, 22.0, 28.0, 34.0)
BORNEO_CROWN_WIDTHS = (5.7, 8.4, 12.3, 14.8, 17.6)


def borneo_forms(family, canopy):
    crowns = np.searchsorted((0.48, 0.89), family) + 2
    return np.where(canopy, crowns, (family >= 0.54).astype(int))


def borneo_plan(form):
    """Keep the boles tall and the upper crowns wide, including rare emergents."""
    trunk = AxisLevel(
        branches=1,
        length=BORNEO_HEIGHTS[form],
        base_radius=(0.090, 0.128, 0.235, 0.326, 0.500)[form],
        tip_radius=(0.012, 0.016, 0.024, 0.038, 0.056)[form],
        bend=(0.115, 0.17, 0.055, 0.085, 0.068)[form],
        bend_variation=0.025,
    )
    limbs = AxisLevel(
        branches=(7, 8, 9, 10, 12)[form],
        length=(2.02, 3.1, 5.4, 6.8, 8.45)[form],
        base_radius=(0.050, 0.072, 0.135, 0.19, 0.25)[form],
        tip_radius=0.007,
        radius_parent_ratio=0.67,
        first=(0.31, 0.39, 0.51, 0.60, 0.65)[form],
        last=0.99,
        angle=(0.99, 0.89, 1.04, 1.12, 1.16)[form],
        angle_tip=0.84,
        angle_variation=0.27,
        length_shape="rounded",
        attachment_jitter=0.43,
        azimuth_variation=0.67,
        bend=0.14,
        bend_variation=0.25,
        tip_scale=0.34,
    )
    twigs = AxisLevel(
        branches=(8, 10, 11, 13, 14)[form],
        length=(1.05, 1.26, 1.52, 1.76, 2.0)[form],
        base_radius=0.026,
        tip_radius=0.0035,
        radius_parent_ratio=0.27,
        first=0.27,
        last=0.98,
        angle=1.06,
        angle_variation=0.31,
        upward_bias=0.13,
        bend=0.18,
        bend_variation=0.32,
        attachment_jitter=0.47,
        azimuth_variation=1.15,
        tip_scale=0.42,
        leaf_internode=0.042,
    )
    sprays = AxisLevel(
        branches=9,
        length=0.63 if form < 2 else 0.79,
        base_radius=0.0065,
        tip_radius=0.0010,
        first=0.18,
        last=0.96,
        radius_parent_ratio=0.54,
        angle=1.04,
        angle_variation=0.32,
        azimuth_variation=0.60,
        upward_bias=0.18,
        bend=0.21,
        bend_variation=0.16,
        attachment_jitter=0.44,
        arrangement="distichous",
        leaf_internode=0.031,
        leaf_sky_alignment=0.56,
    )
    leaves = tuple(
        Blade(
            length=length,
            width=width,
            widest=0.47,
            lobes=0,
            lobe_depth=0,
            bend=-0.23,
            fold=0.15,
            petiole=0.010,
        )
        for length, width in ((0.119, 0.047), (0.132, 0.054), (0.154, 0.063))
    )
    return PlantPlan(37011 + 31 * form, (trunk, limbs, twigs, sprays), leaves)
