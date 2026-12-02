"""Southern Japanese hemlock with short, pectinate needles and spreading limbs."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan, crown_distance
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.plants.tsuga._foliage import ribbon_mesh

TAXON_ID = "outshine:taxon:wcvp:379425"
SPECIES = "Japanese hemlock"
HEIGHTS_M = (7.4, 18.9)
CANOPY_RANGE_M = (14.0, 20.0)
GIRTH_QUANTILES = (0.20, 0.60)
SPRAY_WIDTH_M = 0.085
CROWN_SPRAY_FILL = 0.65
CROWN_SPRAY_SECTORS = 3

MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.101, 0.079, 0.065), 0.93, detail="spruce bark", relief=0.72,
    ),
    f"{SPECIES} foliage": PlantMaterial(
        (0.038, 0.083, 0.029), 0.65, transmission=0.17,
        backface=(0.080, 0.109, 0.062),
    ),
}


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    distance = max(1.0, crown_distance(plant, scale, horizontal_m, eye_above_root_m))
    pixels_per_m = scale * focal_pixels / distance
    if 0.0105 * pixels_per_m >= 3:
        return 1
    pixels = SPRAY_WIDTH_M * pixels_per_m
    return 4 if pixels >= 6 else 16 if pixels >= 1.7 else 32


def foliage_mesh(plant, step):
    if step >= 16:
        return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.43)
    return ribbon_mesh(
        plant, stride=1 if step == 1 else 2,
        lengths=(0.007, 0.015), widths=(0.0017, 0.00245),
    )


@cache
def plan(form):
    age = int(form != 0)
    seed = 50821 + 499 * age
    count = (34, 45)[age]
    lengths = np.random.default_rng(seed).uniform(0.48, 1.0, count)
    stem = AxisLevel(
        1, HEIGHTS_M[age], (0.104, 0.170, 0.147, 0.191)[form], 0.010,
        bend=(0.15, 0.16)[age], bend_variation=0.052,
    )
    limbs = AxisLevel(
        count, (2.11, 3.89)[age], (0.018, 0.054)[age], 0.0023,
        first=(0.26, 0.42)[age], last=0.98, tip_scale=0.34,
        length_shape="rounded", length_scales=tuple(lengths),
        radius_parent_ratio=0.44, attachment_jitter=0.46, azimuth_variation=0.67,
        angle=(1.84, 1.80)[age], angle_tip=0.98, angle_variation=0.27,
        bend=(-0.77, -1.26)[age], bend_variation=0.22, tip_bend=(-1.09, 0.48)[age],
    )
    return conifer_plan(
        seed, stem, limbs, Needle(length=0.0105, radius=0.00086, aspect=0.62),
        spacing=0.0034, spread=(0.41, 0.66)[age], twig_start=0.12,
        twig_shape="rounded", twig_angle=0.92, twig_bend=-0.68,
        twig_arrangement="distichous",
    )
