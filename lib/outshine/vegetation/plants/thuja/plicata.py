"""Western redcedar with flattened scale sprays and a broad rooted bole."""

from functools import cache, partial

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
CROWN_SPRAY_FILL = 0.65
CROWN_SPRAY_SECTORS = 4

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
    stem = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.132, 0.64)[form],
        0.013,
        bend=(0.095, 0.14)[form],
        bend_variation=0.065,
    )
    limbs = AxisLevel(
        (37, 51)[form],
        (2.32, 4.0)[form],
        (0.027, 0.078)[form],
        0.0047,
        first=(0.17, 0.29)[form],
        last=0.98,
        tip_scale=0.18,
        radius_parent_ratio=0.38,
        attachment_jitter=0.46,
        azimuth_variation=0.81,
        angle=(1.78, 1.92)[form],
        angle_tip=0.94,
        angle_variation=0.24,
        bend=(-0.93, -1.17)[form],
        bend_variation=0.26,
        tip_bend=(1.65, 1.80)[form],
    )
    leaf = Needle(length=0.003, radius=0.00031, aspect=0.37)
    return conifer_plan(
        18762 + 237 * form,
        stem,
        limbs,
        leaf,
        spacing=0.009,
        spread=0.57,
        flattened=True,
    )
