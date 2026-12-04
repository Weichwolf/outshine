"""Whorled young and open-crowned mature Scots pine."""

import numpy as np

from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.needle_sprays import twig_sprays

from .._needles import plan_needles
from .materials import BARK as BARK
from .materials import CROWN as CROWN
from .materials import MATERIALS as MATERIALS
from .materials import SPECIES as SPECIES
from .materials import UPPER_BARK as UPPER_BARK
from .materials import bark_transition as bark_transition

TAXON_ID = "outshine:taxon:wcvp:380126"
HEIGHTS_M = (5.6, 17.0)
SPRAY_WIDTH_M = 0.23
NEEDLE_LENGTH_M = 0.058
NEEDLE_RADIUS_M = 0.00065


def foliage_step(form, scale, horizontal_m, eye_above_root_m, focal_pixels):
    length = HEIGHTS_M[form] * scale
    vertical_gap = max(
        (0.18, 0.49)[form] * length - eye_above_root_m,
        eye_above_root_m - length,
        0,
    )
    radius = (1.7, 4.0)[form] * scale
    reach = np.hypot(max(0, horizontal_m - radius), vertical_gap)
    projected = NEEDLE_LENGTH_M * scale * focal_pixels / max(1, reach)
    if projected >= 6:
        return 1
    if projected >= 2.6:
        return 4
    return 16 if projected >= 0.95 else 32


def foliage_mesh(plant, step):
    if step == 1:
        sprays, faces = twig_sprays(plant, 0.15, 3, 6, 0.134)
        needles, detail = plan_needles(plant, 5)
        return np.vstack((sprays, needles)), np.vstack((faces, detail + len(sprays)))
    if step == 4:
        return twig_sprays(plant, 0.22, 3, 4, 0.157)
    if step == 16:
        return twig_sprays(plant, 0.34, 3, 3, 0.134)
    return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M)


def pine_plan(form):
    trunk = AxisLevel(
        1, HEIGHTS_M[form], (0.074, 0.245)[form], 0.012,
        bend=(0.12, 0.24)[form], bend_variation=0.14,
    )
    branches = AxisLevel(
        (30, 29)[form], (1.55, 3.85)[form], (0.024, 0.072)[form], 0.004,
        whorl_size=(4, 3)[form],
        first=(0.19, 0.52)[form], last=0.96,
        tip_scale=(0.24, 0.42)[form], length_shape="rounded",
        radius_parent_ratio=0.46, attachment_jitter=0.34, azimuth_variation=0.69,
        angle=(1.48, 1.45)[form], angle_tip=(0.90, 0.72)[form],
        angle_variation=0.25, bend=(0.22, 0.36)[form], bend_variation=0.17,
    )
    twigs = AxisLevel(
        (8, 11)[form], (0.47, 0.82)[form], 0.0052, 0.001,
        first=0.42, last=0.98, tip_scale=0.51, radius_parent_ratio=0.44,
        attachment_jitter=0.36, azimuth_variation=1.09,
        angle=1.08, angle_tip=0.63, angle_variation=0.24, bend=0.16,
    )
    shoots = AxisLevel(
        4, (0.16, 0.23)[form], 0.0018, 0.00045,
        first=0.32, last=0.96, tip_scale=0.61, radius_parent_ratio=0.52,
        attachment_jitter=0.36, azimuth_variation=1.15,
        angle=0.95, angle_tip=0.55, bend=0.14,
    )
    branches_pattern = NeedlePattern(spacing=0.024, group_size=2, first=0.73, spread=0.14)
    twigs_pattern = NeedlePattern(spacing=0.016, group_size=2, first=0.37, spread=0.14)
    shoots_pattern = NeedlePattern(spacing=0.010, group_size=2, spread=0.14)
    wood = PlantPlan(3511 + 173 * form, (trunk, branches, twigs, shoots), ())
    return NeedledPlant(
        wood, (None, branches_pattern, twigs_pattern, shoots_pattern),
        (Needle(length=NEEDLE_LENGTH_M, radius=NEEDLE_RADIUS_M),),
    )
