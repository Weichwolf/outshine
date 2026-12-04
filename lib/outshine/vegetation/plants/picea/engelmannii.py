"""Upright Engelmann spruce with narrow spires and layered needle sprays."""

from dataclasses import replace
from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import Needle
from outshine.vegetation.coastal_conifer import foliage_step as conifer_foliage_step

from . import abies

TAXON_ID = "outshine:taxon:wcvp:380614"
SPECIES = "Engelmann spruce"
BARK = f"{SPECIES} bark"
LEAVES = f"{SPECIES} foliage"
HEIGHTS_M = (6.25, 17.8)
CROWN_WIDTHS_M = (2.65, 4.35)
DBH_M = 0.35
CROWN_SPRAY_FILL = 0.93
CROWN_SPRAY_SECTORS = 4
MATERIALS = {
    BARK: PlantMaterial((0.104, 0.068, 0.042), 0.90, detail="spruce bark"),
    LEAVES: PlantMaterial((0.039, 0.081, 0.048), 0.69, transmission=0.16),
}


@cache
def plan(form):
    base = abies.spruce_plan(form)
    trunk, branches, twigs, shoots = base.wood.levels
    trunk = replace(trunk, length=HEIGHTS_M[form], base_radius=(0.057, 0.205)[form])
    branches = replace(
        branches,
        branches=(34, 64)[form],
        length=(1.36, 2.45)[form],
        first=(0.14, 0.19)[form],
        angle=(1.55, 1.63)[form],
        angle_tip=0.85,
        tip_scale=0.12,
        bend=0.27,
        length_shape="taper",
    )
    twigs = replace(twigs, length=(0.33, 0.47)[form], bend=0.22)
    shoots = replace(shoots, length=(0.12, 0.17)[form], bend=0.17)
    wood = replace(
        base.wood, seed=380614 + 221 * form, levels=(trunk, branches, twigs, shoots)
    )
    return replace(
        base,
        wood=wood,
        needles=(Needle(length=0.021, radius=0.00060, section="rhombus"),),
    )


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    return conifer_foliage_step(
        plant,
        scale,
        horizontal_m,
        eye_above_root_m,
        focal_pixels,
        width=0.078,
    )


foliage_mesh = abies.foliage_mesh
