"""Slender, pale-barked quaking aspen with small round blades and seasonal foliage."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan

TAXON_ID = "outshine:taxon:wcvp:2917451"
SPECIES = "quaking aspen"
BARK = f"{SPECIES} bark"
HEIGHTS_M = (13.8, 17.4)
CROWN_WIDTHS_M = (4.4, 5.8)
CROWN_FOLIAGE = tuple(
    f"{SPECIES} {colour} foliage"
    for colour in (
        "green",
        "lime",
        "yellow",
        "gold",
        "amber",
    )
)
SEASON_FOLIAGE = (*CROWN_FOLIAGE, None, CROWN_FOLIAGE[0], CROWN_FOLIAGE[0])
LEAF_AREA = (1.0, 0.98, 0.94, 0.83, 0.49, 0.0, 0.25, 0.66)


def _bark(noise, fine, grain, patches):
    eyes = np.clip((noise((7.2, 16.0)) - 0.90) * 2.4, 0, 1)
    fissures = np.clip((noise((16.0, 4.1)) - 0.57) * (0.8 + patches), 0, 1)
    tint = 0.96 + 0.12 * grain + 0.13 * patches - 0.78 * eyes - 0.51 * fissures
    return (
        tint,
        0.78 + 0.12 * fissures,
        0.0015 * fine - 0.006 * eyes,
        0.5 + 0.18 * patches,
    )


MATERIALS = {
    BARK: PlantMaterial(
        (0.48, 0.49, 0.405),
        0.82,
        detail=BARK,
        detail_scale=(1.4, 4.8, 0.027),
        bake_detail=_bark,
        detail_seed=21943,
        smooth=True,
    ),
    **{
        name: PlantMaterial(colour, 0.54, transmission=transmission, backface=backface)
        for name, colour, transmission, backface in zip(
            CROWN_FOLIAGE,
            (
                (0.103, 0.212, 0.048),
                (0.213, 0.274, 0.041),
                (0.348, 0.291, 0.021),
                (0.456, 0.281, 0.018),
                (0.368, 0.167, 0.022),
            ),
            (0.27, 0.29, 0.30, 0.27, 0.19),
            (
                (0.142, 0.239, 0.075),
                (0.23, 0.29, 0.059),
                (0.36, 0.312, 0.036),
                (0.47, 0.309, 0.035),
                (0.353, 0.179, 0.031),
            ),
            strict=True,
        )
    },
}


def season(day, latitude, cohort):
    """Montane seasonal prior, with nearby stems sharing a cohort offset."""
    offset = (cohort - 0.5) * 17
    latitude_offset = (latitude - 39.0) * 1.3
    autumn = day + latitude_offset + offset
    spring = day - latitude_offset + 0.40 * offset
    after_summer = np.searchsorted((258, 262, 266, 276, 286), autumn)
    return np.where(
        day > 200,
        after_summer,
        np.select((spring < 130, spring < 139, spring < 149), (5, 6, 7), default=0),
    )


@cache
def plan(form):
    trunk = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.127, 0.177)[form],
        0.008,
        bend=(0.065, 0.104)[form],
        bend_variation=0.031,
    )
    limbs = AxisLevel(
        (14, 17)[form],
        (2.38, 3.03)[form],
        (0.037, 0.049)[form],
        0.0038,
        first=(0.46, 0.40)[form],
        last=0.98,
        tip_scale=0.21,
        length_shape="rounded",
        angle=(0.88, 1.08)[form],
        angle_tip=0.59,
        angle_variation=0.28,
        radius_parent_ratio=0.54,
        azimuth_variation=0.82,
        attachment_jitter=0.43,
        bend=0.29,
        bend_variation=0.21,
    )
    branchlets = AxisLevel(
        (10, 12)[form],
        (0.65, 0.81)[form],
        0.0072,
        0.0013,
        first=0.24,
        last=0.99,
        tip_scale=0.49,
        length_shape="rounded",
        angle=1.17,
        angle_tip=0.66,
        angle_variation=0.37,
        azimuth_variation=1.05,
        radius_parent_ratio=0.46,
        bend=0.17,
    )
    shoots = AxisLevel(
        10,
        0.42,
        0.0024,
        0.00032,
        first=0.22,
        last=0.97,
        tip_scale=0.59,
        angle=1.26,
        angle_tip=0.96,
        angle_variation=0.38,
        azimuth_variation=1.41,
        radius_parent_ratio=0.49,
        leaf_internode=0.023,
        leaf_sky_alignment=0.42,
        bend=0.13,
        bend_variation=0.17,
        arrangement="spiral",
    )
    leaves = tuple(
        Blade(
            length=length,
            width=width,
            widest=0.47,
            lobes=8,
            lobe_depth=0.035,
            bend=0.14,
            fold=0.18,
            petiole=0.032,
        )
        for length, width in ((0.046, 0.042), (0.056, 0.052), (0.061, 0.052))
    )
    return PlantPlan(2917451 + form * 1823, (trunk, limbs, branchlets, shoots), leaves)
