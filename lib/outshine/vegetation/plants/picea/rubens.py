"""Red spruce with wind-stunted whorls above the sheltering shrub layer."""

from dataclasses import replace
from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import Needle

from . import abies

TAXON_ID = "outshine:taxon:wcvp:380751"
SPECIES = "red spruce"
BARK = f"{SPECIES} bark"
FOLIAGE = f"{SPECIES} foliage"
VARIANTS = 4
TEMPLATE_HEIGHT_M = 4.0
NEEDLE_LENGTH_M = 0.013
MATERIALS = {
    BARK: PlantMaterial((0.091, 0.069, 0.054), 0.91, detail=abies.BARK),
    FOLIAGE: PlantMaterial((0.071, 0.114, 0.039), 0.68, transmission=0.17),
}


def wind_exposed_plan(variant):
    """Use +X as lee in the template. The planted tree carries world heading."""
    base = abies.spruce_plan(0)
    trunk, branches, twigs, shoots = base.wood.levels
    trunk = replace(trunk, length=TEMPLATE_HEIGHT_M, base_radius=0.065, bend=0.041)
    branches = replace(
        branches, branches=37 + 2 * variant, whorl_size=3, length=1.73,
        first=0.057, last=0.98, angle=1.61, angle_tip=1.05, tip_scale=0.11,
        bend=0.14, tip_bend=0.43, attachment_jitter=0.35, azimuth_variation=0.46,
    )
    twigs = replace(
        twigs, branches=10, length=0.32, angle=1.12, angle_tip=0.67,
        branch_arrangement="distichous", bend=0.18,
    )
    shoots = replace(shoots, branches=3, length=0.102, angle=0.90)
    wood = replace(base.wood, seed=380751 + 73 * variant, levels=(trunk, branches, twigs, shoots))
    scales = []
    for path in wood.children(()):
        limb = wood.axis(path)
        shelter = np.clip((0.31 - limb.parent_parameter) / 0.20, 0, 1)
        leeward = np.clip((limb.frame[0, 1] + 0.38) / 1.32, 0, 1)
        variation = 0.90 + 0.10 * np.sin(11.0 * limb.phase)
        scales.append(float(variation * (0.12 + 0.88 * max(leeward, 0.82 * shelter))))
    branches = replace(branches, length_scales=tuple(scales))
    return replace(
        base, wood=replace(wood, levels=(trunk, branches, twigs, shoots)),
        patterns=(None, None, *base.patterns[2:]),
        needles=(Needle(length=NEEDLE_LENGTH_M, radius=0.00053, section="rhombus"),),
    )


foliage_mesh = abies.foliage_mesh


@cache
def template(variant, step):
    from outshine.vegetation.woodland import geometry

    meshes = geometry(wind_exposed_plan(variant), step, has_stem=True, species=SPECIES)
    return {name: (np.asarray(vertices), np.asarray(faces)) for name, (vertices, faces) in meshes.items()}


@cache
def crown_radius(variant):
    return max(np.linalg.norm(vertices[:, :2], axis=1).max()
               for vertices, _ in template(variant, 4).values())
