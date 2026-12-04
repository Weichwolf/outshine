"""Narrow-crowned black spruce forms for the peatland recipe."""

import numpy as np

from outshine.materials.plant import PlantMaterial, conifer_shoot
from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)
from outshine.vegetation.coastal_conifer import foliage_step as conifer_foliage_step
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.needle_sprays import sample_needles, twig_sprays

TAXON_ID = "outshine:taxon:wcvp:380589"
SPECIES = "black spruce"
HEIGHTS_M = (2.35, 7.8)
NEEDLE_LENGTH_M = 0.010
CROWN = f"{SPECIES} shoot canopy"
# Keep the narrow envelope while retaining foliage between the branch tips.
CROWN_SPRAY_FILL = 1.27
CROWN_SPRAY_SECTORS = 2
CROWN_SPRAY_BANDS = 7

MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.097, 0.077, 0.065), 0.91, detail="spruce bark",
    ),
    f"{SPECIES} foliage": PlantMaterial(
        (0.061, 0.119, 0.087), 0.69, transmission=0.15,
    ),
}
MATERIALS[CROWN] = conifer_shoot(MATERIALS[f"{SPECIES} foliage"])


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    return conifer_foliage_step(
        plant, scale, horizontal_m, eye_above_root_m, focal_pixels, width=0.18,
    )


def plan(form):
    bole = AxisLevel(
        1, HEIGHTS_M[form], (0.037, 0.094)[form], 0.005,
        bend=(0.15, 0.08)[form], bend_variation=0.11,
    )
    branches = AxisLevel(
        (24, 37)[form], (0.73, 1.28)[form], (0.012, 0.029)[form], 0.002,
        whorl_size=4, first=(0.10, 0.32)[form], last=0.98,
        tip_scale=0.19, length_shape="rounded", radius_parent_ratio=0.47,
        attachment_jitter=0.37, azimuth_variation=0.67,
        angle=(1.50, 1.71)[form], angle_tip=1.08, angle_variation=0.32,
        bend=0.24, bend_variation=0.21,
    )
    twigs = AxisLevel(
        (7, 10)[form], (0.19, 0.34)[form], 0.0035, 0.0007,
        first=0.25, last=0.98, tip_scale=0.43, radius_parent_ratio=0.46,
        attachment_jitter=0.29, azimuth_variation=0.87,
        angle=1.11, angle_tip=0.58, bend=0.15, bend_variation=0.21,
    )
    shoots = AxisLevel(
        3, (0.086, 0.13)[form], 0.0013, 0.00030,
        first=0.34, last=0.97, tip_scale=0.49, radius_parent_ratio=0.49,
        attachment_jitter=0.33, azimuth_variation=1.13,
        angle=0.89, bend=0.15,
    )
    wood = PlantPlan(35089 + form * 113, (bole, branches, twigs, shoots), ())
    needles = NeedlePattern(spacing=0.0022, group_size=1, short_length=0.0004)
    limb = NeedlePattern(spacing=0.0032, group_size=1, first=0.62, short_length=0.0004)
    return NeedledPlant(
        wood, (None, limb, needles, needles),
        (Needle(length=NEEDLE_LENGTH_M, radius=0.00052, section="rhombus"),),
    )


def foliage_mesh(plant, step):
    if step == 1:
        vertices, faces = twig_sprays(plant, 0.074, 4, 8, 0.041, end_span_m=0.025)
        needle = plant.needles[0].mesh(2, 4, axial_sampling="profile")
        near, indices = sample_needles(plant, 24, needle["vertices"], needle["faces"])
        return np.vstack((vertices, near)), np.vstack((faces, indices + len(vertices)))
    if step == 4:
        return twig_sprays(plant, 0.12, 3, 4, 0.053, end_span_m=0.035)
    if step == 16:
        return twig_sprays(plant, 0.19, 3, 3, 0.056, end_span_m=0.035)
    return needle_sprays(plant, step, spray_width=0.089)
