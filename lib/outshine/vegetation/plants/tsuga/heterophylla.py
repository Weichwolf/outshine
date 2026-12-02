"""Western hemlock with a narrow crown and pendent lateral sprays."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan, crown_distance
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.plants.tsuga._foliage import ribbon_mesh

TAXON_ID = "outshine:taxon:wcvp:379395"
SPECIES = "western hemlock"
HEIGHTS_M = (8.4, 35.0)
DBH_M = 0.57
SPRAY_WIDTH_M = 0.09
CROWN_SPRAY_FILL = 0.63
TYPICAL_NEEDLE_LENGTH_M = 0.0145

MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.107, 0.071, 0.055),
        0.91,
        detail="spruce bark",
    ),
    f"{SPECIES} foliage": PlantMaterial(
        (0.041, 0.098, 0.036), 0.63, transmission=0.18, backface=(0.070, 0.111, 0.065)
    ),
}


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    distance = max(1.0, crown_distance(plant, scale, horizontal_m, eye_above_root_m))
    pixels_per_m = scale * focal_pixels / distance
    if TYPICAL_NEEDLE_LENGTH_M * pixels_per_m >= 3.0:
        return 1
    spray_pixels = SPRAY_WIDTH_M * pixels_per_m
    if spray_pixels >= 6.0:
        return 4
    return 16 if spray_pixels >= 1.7 else 32


def foliage_mesh(plant, step):
    if step >= 16:
        return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.46)
    return ribbon_mesh(
        plant, stride=1 if step == 1 else 2,
        lengths=(0.009, 0.020), widths=(0.00095, 0.00165),
    )


@cache
def plan(form):
    seed = 56584 + 953 * form
    limb_count = (34, 48)[form]
    lengths = np.random.default_rng(seed).uniform(0.58, 1.0, limb_count)
    if form == 0:
        # Keep the shaded lower limbs shorter than the crown above them.
        lengths *= np.interp(np.linspace(0, 1, limb_count), (0, 0.38), (0.55, 1.0))
    stem = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.103, 0.36)[form],
        0.007,
        bend=(0.15, 0.25)[form],
        bend_variation=0.055,
    )
    limbs = AxisLevel(
        limb_count,
        (2.12, 3.48)[form],
        (0.017, 0.049)[form],
        (0.0015, 0.0026)[form],
        first=(0.20, 0.47)[form],
        last=0.99,
        tip_scale=0.24,
        length_shape=("rounded", "taper")[form],
        length_scales=tuple(lengths.tolist()),
        radius_parent_ratio=0.44,
        attachment_jitter=0.45,
        azimuth_variation=0.69,
        angle=(2.03, 1.83)[form],
        angle_tip=1.05,
        angle_variation=0.33,
        # Young limbs spread gently near the bole and turn down at their ends.
        bend=(-0.72, -0.93)[form],
        bend_variation=0.25,
        tip_bend=(-1.69, -0.22)[form],
    )
    needle = Needle(length=0.018, radius=0.00056, aspect=0.58)
    shoots = None
    if form == 0:
        # The shorter proximal shoot leaves room for the distal forks.
        shoots = AxisLevel(
            4,
            0.20,
            0.002,
            0.00041,
            first=0.21,
            last=0.94,
            tip_scale=0.40,
            radius_parent_ratio=0.44,
            attachment_jitter=0.32,
            azimuth_variation=0.58,
            angle=0.91,
            angle_tip=0.52,
            bend=-0.59,
            branch_arrangement="distichous",
            length_scales=(0.47, 0.91, 1.0, 1.0),
        )
    return conifer_plan(
        seed, stem, limbs, needle, spacing=0.0034, spread=(0.38, 0.48)[form],
        twig_start=(0.09, 0.25)[form],
        twig_shape=("rounded", "taper")[form],
        # Young sprays interleave short internodal shoots with longer laterals.
        twig_arrangement=("distichous", "spiral")[form],
        twig_length_scales=(
            (0.72, 0.98, 0.68, 0.96, 1.0, 0.88, 0.65, 0.95, 0.78, 0.64, 0.73),
            (),
        )[form],
        twig_angle=(0.79, 1.02)[form],
        twig_bend=(-1.05, -0.43)[form],
        shoots=shoots,
    )
