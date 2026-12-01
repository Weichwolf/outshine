"""Western hemlock with a narrow crown and pendent lateral sprays."""

from functools import cache, partial

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan
from outshine.vegetation.montane_trees import needle_sprays

TAXON_ID = "outshine:taxon:wcvp:379395"
SPECIES = "western hemlock"
HEIGHTS_M = (8.4, 35.0)
DBH_M = 0.57
SPRAY_WIDTH_M = 0.18
CROWN_SPRAY_FILL = 0.78

MATERIALS = {
    f"{SPECIES} bark": PlantMaterial(
        (0.107, 0.071, 0.055),
        0.91,
        detail="spruce bark",
    ),
    f"{SPECIES} foliage": PlantMaterial((0.041, 0.098, 0.036), 0.63, transmission=0.18),
}

foliage_mesh = partial(needle_sprays, spray_width=SPRAY_WIDTH_M, cross_width=0.46)


@cache
def plan(form):
    stem = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.103, 0.36)[form],
        0.007,
        bend=(0.15, 0.25)[form],
        bend_variation=0.055,
    )
    limbs = AxisLevel(
        (34, 48)[form],
        (1.81, 3.0)[form],
        (0.026, 0.066)[form],
        0.0038,
        first=(0.20, 0.47)[form],
        last=0.99,
        tip_scale=0.14,
        radius_parent_ratio=0.44,
        attachment_jitter=0.45,
        azimuth_variation=0.69,
        angle=(1.63, 1.75)[form],
        angle_tip=1.19,
        angle_variation=0.23,
        bend=(0.42, 0.62)[form],
        bend_variation=0.18,
    )
    needle = Needle(length=0.018, radius=0.00056, aspect=0.58)
    return conifer_plan(
        56584 + 953 * form, stem, limbs, needle, spacing=0.0034, spread=0.48
    )
