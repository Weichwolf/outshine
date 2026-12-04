"""Open, irregular jack pine crowns with short paired needles."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial, conifer_shoot
from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)
from outshine.vegetation.coastal_conifer import crown_distance
from outshine.vegetation.montane_trees import needle_sprays

from ._needles import plan_needles

TAXON_ID = "outshine:taxon:wcvp:380544"
SPECIES = "jack pine"
BARK = f"{SPECIES} bark"
FOLIAGE = f"{SPECIES} foliage"
CROWN = f"{SPECIES} shoot canopy"
HEIGHTS_M = (4.65, 13.8)
# Match the projected foliage of the detailed branch tiers in both crown LODs.
CROWN_SPRAY_FILL = 1.10
CROWN_SPRAY_SECTORS = 2
CROWN_SPRAY_BANDS = 7
SPRAY_WIDTH_M = 0.19
NEEDLE_LENGTH_M = 0.032

MATERIALS = {
    BARK: PlantMaterial((0.123, 0.098, 0.073), 0.93, detail="spruce bark", relief=0.64),
    FOLIAGE: PlantMaterial((0.091, 0.127, 0.044), 0.70, transmission=0.18),
}
MATERIALS[CROWN] = conifer_shoot(MATERIALS[FOLIAGE])


@cache
def plan(form):
    seed = 380544 + 3761 * form
    count = (20, 30)[form]
    variation = np.random.default_rng(seed).uniform(0.59, 1.0, count)
    stem = AxisLevel(
        1, HEIGHTS_M[form], (0.056, 0.186)[form], 0.009,
        bend=(0.11, 0.15)[form], bend_variation=0.13,
    )
    branches = AxisLevel(
        count, (1.12, 2.25)[form], (0.022, 0.044)[form], 0.004,
        whorl_size=3, first=(0.29, 0.52)[form], last=0.985, tip_scale=0.31,
        radius_parent_ratio=0.56, length_shape="rounded", length_scales=tuple(variation),
        angle=1.55, angle_tip=1.16, angle_variation=0.41,
        bend=0.23, tip_bend=0.23, bend_variation=0.45, attachment_jitter=0.46, azimuth_variation=0.69,
    )
    twigs = AxisLevel(
        8, (0.31, 0.49)[form], 0.0072, 0.0009, first=0.38, last=0.98,
        tip_scale=0.41, radius_parent_ratio=0.46, bend=0.17, bend_variation=0.31,
        angle=0.93, angle_tip=0.66, angle_variation=0.33, azimuth_variation=1.11,
    )
    shoots = AxisLevel(
        4, (0.095, 0.15)[form], 0.0018, 0.00037, first=0.33, last=0.99,
        tip_scale=0.58, radius_parent_ratio=0.48, angle=0.83, bend=0.26,
    )
    needles = NeedlePattern(
        spacing=0.0063, group_size=2, pitch=0.73, spread=0.34, first=0.22,
        short_length=0.003, scale_variation=0.24,
    )
    wood = PlantPlan(seed, (stem, branches, twigs, shoots), ())
    return NeedledPlant(
        wood, (None, None, needles, needles),
        (Needle(length=NEEDLE_LENGTH_M, radius=0.00066, aspect=0.64),),
    )


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    distance = max(1, crown_distance(plant, scale, horizontal_m, eye_above_root_m))
    pixels_per_m = scale * focal_pixels / distance
    if NEEDLE_LENGTH_M * pixels_per_m >= 4:
        return 1
    pixels = SPRAY_WIDTH_M * pixels_per_m
    return 4 if pixels >= 7 else 16 if pixels >= 1.6 else 32


def foliage_mesh(plant, step):
    if step == 1:
        return plan_needles(plant, stride=2)
    return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.59)
