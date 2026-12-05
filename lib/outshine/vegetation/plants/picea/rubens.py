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
MATERIALS = {
    BARK: PlantMaterial((0.091, 0.069, 0.054), 0.91, detail=abies.BARK),
    FOLIAGE: PlantMaterial((0.062, 0.107, 0.035), 0.68, transmission=0.17),
}


def wind_exposed_plan(variant):
    """Use +X as lee in the template. The planted tree carries world heading."""
    base = abies.spruce_plan(0)
    trunk, branches, twigs, shoots = base.wood.levels
    trunk = replace(trunk, length=TEMPLATE_HEIGHT_M, base_radius=0.065, bend=0.041)
    branches = replace(
        branches, branches=34 + 2 * variant, length=1.49, first=0.085, last=0.99,
        angle=1.55, angle_tip=0.93, tip_scale=0.16, bend=0.18, tip_bend=0.46,
        attachment_jitter=0.38, azimuth_variation=0.53,
    )
    twigs = replace(twigs, branches=8, length=0.23, angle=1.01, bend=0.24)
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
        needles=(Needle(length=0.013, radius=0.00053, section="rhombus"),),
    )


foliage_mesh = abies.foliage_mesh


@cache
def template(variant, step):
    from outshine.vegetation.woodland import geometry

    meshes = geometry(wind_exposed_plan(variant), step, has_stem=True, species=SPECIES)
    return {name: (np.asarray(vertices), np.asarray(faces)) for name, (vertices, faces) in meshes.items()}


def recorded_geometry(variant, distance_m, height_m, canopy_ns_m, angle, clearance):
    step = 4 if distance_m < 22 else 16 if distance_m < 65 else 32
    meshes = template(variant, step)
    # Fit the crown to the observed north-south span after azimuth is applied.
    height_scale = height_m / TEMPLATE_HEIGHT_M
    azimuth = np.array((np.sin(angle), np.cos(angle)))
    crown = template(variant, 16)[FOLIAGE][0][:, :2]
    span = np.ptp(crown @ azimuth)
    footprint = max(
        np.linalg.norm(vertices[:, :2], axis=1).max()
        for vertices, _ in template(variant, 4).values()
    )
    width_scale = min(canopy_ns_m / span, 1.45 * height_scale)
    if clearance <= footprint * width_scale + 0.12:
        return None
    fitted = {
        name: (vertices * (width_scale, width_scale, height_scale) - (0, 0, 0.035), faces)
        for name, (vertices, faces) in meshes.items()
    }
    return fitted
