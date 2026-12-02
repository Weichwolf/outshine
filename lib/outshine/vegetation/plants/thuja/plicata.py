"""Western redcedar with flattened scale sprays and a broad rooted bole."""

from functools import cache, partial

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan
from outshine.vegetation.coastal_conifer import foliage_step as coastal_foliage_step
from outshine.vegetation.montane_trees import needle_sprays

TAXON_ID = "outshine:taxon:wcvp:378546"
SPECIES = "western redcedar"
HEIGHTS_M = (8.7, 34.0)
DBH_M = 0.90
SPRAY_WIDTH_M = 0.23
CROWN_SPRAY_FILL = 0.74
CROWN_SPRAY_SECTORS = 3

MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.124, 0.066, 0.044),
        0.92,
        detail="redwood bark",
        relief=0.44,
    ),
    f"{SPECIES} foliage": PlantMaterial((0.051, 0.097, 0.038), 0.62, transmission=0.20),
}

foliage_mesh = partial(needle_sprays, spray_width=SPRAY_WIDTH_M, cross_width=0.28)
foliage_step = partial(coastal_foliage_step, width=SPRAY_WIDTH_M)


@cache
def plan(form):
    seed = 18762 + 237 * form
    limb_count = (37, 51)[form]
    lengths = np.random.default_rng(seed).uniform(0.40, 1.0, limb_count)
    stem = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.132, 0.64)[form],
        0.013,
        bend=(0.095, 0.14)[form],
        bend_variation=0.065,
    )
    limbs = AxisLevel(
        limb_count,
        (2.55, 4.40)[form],
        (0.022, 0.056)[form],
        (0.0022, 0.0035)[form],
        first=(0.17, 0.29)[form],
        last=0.98,
        # Let the shaded lower limbs and the leading crown taper in toward the bole.
        tip_scale=0.47,
        length_shape="rounded",
        length_scales=tuple(lengths.tolist()),
        radius_parent_ratio=0.38,
        attachment_jitter=0.46,
        azimuth_variation=0.81,
        angle=(1.86, 2.15)[form],
        angle_tip=0.94,
        angle_variation=0.37,
        # Mature limbs dip farther before their finer ends turn back up.
        bend=(-0.93, -1.75)[form],
        bend_variation=0.26,
        tip_bend=(1.65, 2.56)[form],
    )
    leaf = Needle(length=0.003, radius=0.00031, aspect=0.37)
    return conifer_plan(
        seed,
        stem,
        limbs,
        leaf,
        spacing=0.009,
        spread=0.86,
        flattened=True,
        # Start the fans inboard and give them their widest spread along the limb.
        twig_start=0.12,
        twig_shape="rounded",
    )
