"""Layered mountain crown and flattened sprays of the Taiwan fir."""

from functools import cache

from outshine.materials.plant import PlantMaterial, conifer_shoot
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan, crown_distance
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.needle_ribbons import ribbon_mesh

TAXON_ID = "outshine:taxon:wcvp:381842"
SPECIES = "Taiwan fir"
BARK = f"{SPECIES} bark"
FOLIAGE = f"{SPECIES} foliage"
CROWN = f"{SPECIES} shoot canopy"
HEIGHTS_M = (5.6, 15.2)
ADULT_SCALE = (0.76, 1.20)
SPRAY_WIDTH_M = 0.124
LEAF_LENGTHS_M = (0.010, 0.015)
LEAF_WIDTHS_M = (0.00155, 0.00225)
CROWN_SPRAY_FILL = 0.86
CROWN_SPRAY_SECTORS = 2
CROWN_SPRAY_BANDS = 7

MATERIALS = {
    BARK: PlantMaterial((0.104, 0.081, 0.063), 0.93, detail="spruce bark", relief=0.80),
    FOLIAGE: PlantMaterial(
        (0.044, 0.095, 0.029), 0.63, transmission=0.16,
        backface=(0.089, 0.124, 0.065),
    ),
}
MATERIALS[CROWN] = conifer_shoot(MATERIALS[FOLIAGE])


@cache
def plan(form):
    stem = AxisLevel(
        1, HEIGHTS_M[form], (0.081, 0.207)[form], 0.011,
        bend=0.065, bend_variation=0.043,
    )
    branches = AxisLevel(
        (37, 68)[form], (1.25, 2.82)[form], (0.024, 0.058)[form], 0.0045,
        first=(0.12, 0.19)[form], last=0.98, whorl_size=(4, 5)[form],
        tip_scale=0.18, radius_parent_ratio=0.55, attachment_jitter=0.28,
        azimuth_variation=0.44, angle=1.69, angle_tip=0.92, angle_variation=0.20,
        bend=0.26, bend_variation=0.15,
    )
    return conifer_plan(
        381842 + 83 * form, stem, branches,
        Needle(length=0.0125, radius=0.001, aspect=0.22, taper_start=0.85),
        spacing=0.0029, spread=(0.34, 0.57)[form], twig_arrangement="distichous",
        twig_bend=0.20,
    )


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    distance = max(1, crown_distance(plant, scale, horizontal_m, eye_above_root_m))
    pixels_per_m = scale * focal_pixels / distance
    if LEAF_LENGTHS_M[1] * pixels_per_m >= 3:
        return 1
    pixels = SPRAY_WIDTH_M * pixels_per_m
    return 4 if pixels >= 6 else 32


def foliage_mesh(plant, step):
    if step >= 16:
        return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.43)
    return ribbon_mesh(
        plant, stride=1 if step == 1 else 2,
        lengths=LEAF_LENGTHS_M, widths=LEAF_WIDTHS_M, blunt_tip=True,
    )
