"""Hinoki cypress, with stringy bark and flattened fans of scale foliage."""

from functools import cache, partial

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan
from outshine.vegetation.coastal_conifer import foliage_step as spray_step
from outshine.vegetation.montane_trees import needle_sprays

TAXON_ID = "outshine:taxon:wcvp:382841"
SPECIES = "hinoki cypress"
HEIGHTS_M = (6.5, 15.3)
CANOPY_RANGE_M = (14.0, 17.0)
GIRTH_QUANTILES = (0.25, 0.65)
SPRAY_WIDTH_M = 0.154
CROWN_SPRAY_FILL = 0.86
CROWN_SPRAY_SECTORS = 3

MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.123, 0.069, 0.047), 0.91, detail="redwood bark", relief=0.39,
    ),
    f"{SPECIES} foliage": PlantMaterial(
        (0.037, 0.073, 0.027), 0.66, transmission=0.20,
        backface=(0.058, 0.090, 0.049),
    ),
}
foliage_step = partial(spray_step, width=SPRAY_WIDTH_M)


def foliage_mesh(plant, step):
    if step >= 16:
        # Retain projected cover when the small side fans merge into their parent.
        return needle_sprays(plant, step, spray_width=1.10 * SPRAY_WIDTH_M, cross_width=0.54)
    return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.24)


@cache
def plan(form):
    age = int(form != 0)
    seed = 34289 + 491 * age
    count = (30, 43)[age]
    lengths = np.random.default_rng(seed).uniform(0.57, 1.0, count)
    stem = AxisLevel(
        # Juvenile, medium, slender and stout adult stems share their age geometry.
        1, HEIGHTS_M[age], (0.090, 0.145, 0.102, 0.175)[form], 0.009,
        bend=(0.12, 0.091)[age], bend_variation=0.049,
    )
    limbs = AxisLevel(
        count, (1.91, 3.42)[age], (0.020, 0.038)[age], 0.0018,
        first=(0.24, 0.44)[age], last=0.98, tip_scale=0.27,
        length_shape="rounded", length_scales=tuple(lengths),
        radius_parent_ratio=0.45, attachment_jitter=0.43, azimuth_variation=0.59,
        angle=(1.86, 1.93)[age], angle_tip=0.76, angle_variation=0.26,
        bend=(-0.60, -0.82)[age], bend_variation=0.17, tip_bend=(1.31, 1.72)[age],
    )
    return conifer_plan(
        seed, stem, limbs, Needle(length=0.0025, radius=0.00030, aspect=0.46),
        spacing=0.0061, spread=(0.43, 0.62)[age], flattened=True,
        twig_start=0.18, twig_shape="rounded", twig_angle=1.05,
        twig_bend=0.12, twig_arrangement="distichous",
    )
