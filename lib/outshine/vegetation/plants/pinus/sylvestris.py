"""Whorled young and open-crowned mature Scots pine."""

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)

from ._sylvestris_materials import lower_bark, upper_bark

TAXON_ID = "outshine:taxon:wcvp:380126"
SPECIES = "Scots pine"
HEIGHTS_M = (5.6, 17.0)
SPRAY_WIDTH_M = 0.23
BARK = f"{SPECIES} bark"
UPPER_BARK = f"{SPECIES} upper bark"

MATERIALS = {
    BARK: PlantMaterial(
        (0.128, 0.095, 0.076), 0.90,
        detail=BARK, detail_scale=(1.22, 11.7, 0.046),
        bake_detail=lower_bark, detail_seed=42071, blend_to=UPPER_BARK,
    ),
    UPPER_BARK: PlantMaterial(
        (0.207, 0.105, 0.058), 0.84,
        detail=UPPER_BARK, detail_scale=(0.57, 7.6, 0.011),
        bake_detail=upper_bark, detail_seed=17437,
    ),
    "Scots pine foliage": PlantMaterial((0.06, 0.126, 0.073), 0.64, transmission=0.16),
}


def bark_transition(vertices, length, *, base_z=0.0, scale=1.0):
    fraction = (np.asarray(vertices)[:, 2] - base_z) / (length * scale)
    onset = 0.20 if length < 9.0 else 0.32
    return np.clip((fraction - onset) / 0.36, 0, 1).astype("f4")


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
    branches_pattern = NeedlePattern(spacing=0.024, group_size=2, first=0.73)
    twigs_pattern = NeedlePattern(spacing=0.016, group_size=2, first=0.37)
    shoots_pattern = NeedlePattern(spacing=0.010, group_size=2)
    wood = PlantPlan(3511 + 173 * form, (trunk, branches, twigs, shoots), ())
    return NeedledPlant(
        wood, (None, branches_pattern, twigs_pattern, shoots_pattern), (Needle(length=0.058),),
    )
