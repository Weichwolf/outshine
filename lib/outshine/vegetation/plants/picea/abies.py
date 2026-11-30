"""Whorled branch architecture of Picea abies."""

from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)

TAXON_ID = "outshine:taxon:wcvp:380406"

NEEDLE_SPACING_M = 0.012


NEEDLES_PER_GROUP = 5


def spruce_plan(form):
    trunk = AxisLevel(
        1,
        (4.8, 11.1)[form],
        (0.063, 0.172)[form],
        0.009,
        bend=0.075,
        bend_variation=0.045,
    )
    branches = AxisLevel(
        (36, 55)[form],
        (1.22, 2.95)[form],
        (0.021, 0.047)[form],
        0.004,
        whorl_size=(4, 5)[form],
        first=(0.13, 0.25)[form],
        last=0.97,
        tip_scale=0.14,
        radius_parent_ratio=0.47,
        attachment_jitter=0.23,
        azimuth_variation=0.41,
        angle=(1.57, 1.86)[form],
        angle_tip=(0.97, 1.06)[form],
        angle_variation=0.16,
        bend=0.21,
        bend_variation=0.12,
    )
    twigs = AxisLevel(
        (11, 15)[form],
        (0.34, 0.66)[form],
        0.0048,
        0.0010,
        first=0.14,
        last=0.98,
        tip_scale=0.26,
        radius_parent_ratio=0.52,
        attachment_jitter=0.25,
        azimuth_variation=0.75,
        angle=1.19,
        angle_tip=0.59,
        bend=0.15,
    )
    shoots = AxisLevel(
        4,
        (0.14, 0.18)[form],
        0.0016,
        0.00042,
        first=0.19,
        last=0.91,
        tip_scale=0.43,
        radius_parent_ratio=0.50,
        attachment_jitter=0.28,
        azimuth_variation=1.04,
        angle=0.88,
        angle_tip=0.64,
        bend=0.19,
    )
    pattern = NeedlePattern(spacing=NEEDLE_SPACING_M, group_size=NEEDLES_PER_GROUP)
    wood = PlantPlan(2941 + 83 * form, (trunk, branches, twigs, shoots), ())
    branch_pattern = NeedlePattern(
        spacing=NEEDLE_SPACING_M, group_size=NEEDLES_PER_GROUP, first=0.30
    )
    return NeedledPlant(
        wood, (None, branch_pattern, pattern, pattern), (Needle(length=0.024),)
    )
