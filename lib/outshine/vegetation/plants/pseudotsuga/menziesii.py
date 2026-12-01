"""Coastal Douglas-fir with a high crown and deeply furrowed mature bark."""

from functools import cache, partial

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan
from outshine.vegetation.coastal_conifer import foliage_step as coastal_foliage_step
from outshine.vegetation.montane_trees import needle_sprays

TAXON_ID = "outshine:taxon:wcvp:379633"
SPECIES = "coastal Douglas-fir"
HEIGHTS_M = (10.3, 41.0)
DBH_M = 0.82
SPRAY_WIDTH_M = 0.23
CROWN_SPRAY_FILL = 0.72


def bark_detail(noise, fine, grain, patches):
    plates = noise((18, 4.0)) + 0.48 * noise((37, 10))
    fissures = np.exp(-(((plates + 0.15) / 0.23) ** 2))
    height = (
        0.010 * np.clip(0.56 + 1.04 * plates, 0, 1) - 0.007 * fissures + 0.0011 * fine
    )
    tint = 0.94 + 0.22 * plates - 0.36 * fissures + 0.14 * patches + 0.048 * fine
    return tint, 0.91 + 0.04 * fissures + 0.02 * grain, height, 0.5 + 0.15 * patches


MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.128, 0.085, 0.059),
        0.91,
        detail=f"{SPECIES} bark",
        bake_detail=bark_detail,
        detail_seed=19023,
        relief=0.78,
    ),
    f"{SPECIES} foliage": PlantMaterial((0.044, 0.092, 0.031), 0.64, transmission=0.17),
}

foliage_mesh = partial(needle_sprays, spray_width=SPRAY_WIDTH_M, cross_width=0.62)
foliage_step = partial(coastal_foliage_step, width=SPRAY_WIDTH_M)


@cache
def plan(form):
    stem = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.14, 0.50)[form],
        0.015,
        bend=(0.07, 0.11)[form],
        bend_variation=0.048,
    )
    limbs = AxisLevel(
        (36, 47)[form],
        (2.4, 4.3)[form],
        (0.033, 0.085)[form],
        0.006,
        whorl_size=(4, 4)[form],
        first=(0.24, 0.51)[form],
        last=0.98,
        tip_scale=(0.12, 0.32)[form],
        length_shape="rounded" if form else "taper",
        radius_parent_ratio=0.44,
        attachment_jitter=0.46,
        azimuth_variation=0.65,
        angle=(1.56, 1.65)[form],
        angle_tip=0.87,
        angle_variation=0.22,
        bend=0.32,
        bend_variation=0.22,
    )
    needle = Needle(length=0.027, radius=0.00066, aspect=0.66)
    return conifer_plan(
        38163 + 257 * form, stem, limbs, needle, spacing=0.005, spread=0.72
    )
