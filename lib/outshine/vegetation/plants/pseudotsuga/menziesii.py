"""Coastal Douglas-fir with a high crown and deeply furrowed mature bark."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Needle
from outshine.vegetation.coastal_conifer import conifer_plan, crown_distance
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.needle_sprays import sample_needles, twig_sprays

TAXON_ID = "outshine:taxon:wcvp:379633"
SPECIES = "coastal Douglas-fir"
HEIGHTS_M = (10.3, 41.0)
DBH_M = 0.82
NEEDLE = Needle(length=0.027, radius=0.00066, aspect=0.66)
SPRAY_WIDTH_M = 0.18
CROWN_SPRAY_FILL = 0.74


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


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels):
    distance = crown_distance(plant, scale, horizontal_m, eye_above_root_m)
    pixels_per_m = scale * focal_pixels / max(1.0, distance)
    needle_pixels = NEEDLE.length * pixels_per_m
    if needle_pixels >= 3.0:
        return 1
    if needle_pixels >= 1.15:
        return 4
    return 16 if SPRAY_WIDTH_M * pixels_per_m >= 1.7 else 32


def foliage_mesh(plant, step):
    if step >= 32:
        return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.62)
    if step == 16:
        return twig_sprays(plant, 0.24, 3, 3, 0.072, end_span_m=0.050)
    needles, faces = needle_ribbons(plant, stride=1 if step == 1 else 2)
    # Keep unresolved side shoots fixed when the needle detail changes.
    sprays, lobes = twig_sprays(plant, 0.15, 3, 5, 0.064, end_span_m=0.038)
    return np.vstack((needles, sprays)), np.vstack((faces, lobes + len(needles)))


def needle_ribbons(plant, *, stride):
    needle = plant.needles[0]
    # Widen the retained needles as their physical width falls below a pixel.
    radius = needle.radius * (1.0 if stride == 1 else 4.0)
    length = needle.length
    vertices = np.array(
        [
            [0, 0, 0],
            [radius, 0.38 * length, 0],
            [0, length, 0.09 * length],
            [-radius, 0.38 * length, 0],
        ]
    )
    return sample_needles(plant, stride, vertices, np.array([[0, 1, 2], [0, 2, 3]]))


@cache
def plan(form):
    seed = 38163 + 257 * form
    limb_count = (36, 47)[form]
    lengths = np.random.default_rng(seed).uniform(0.52, 1.0, limb_count)
    stem = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.14, 0.50)[form],
        0.015,
        bend=(0.07, 0.11)[form],
        bend_variation=0.048,
    )
    limbs = AxisLevel(
        limb_count,
        (2.15, 4.3)[form],
        (0.0175, 0.070)[form],
        (0.0012, 0.0038)[form],
        whorl_size=4,
        first=(0.24, 0.51)[form],
        last=0.98,
        tip_scale=(0.36, 0.32)[form],
        length_shape="rounded",
        length_scales=tuple(lengths.tolist()),
        radius_parent_ratio=0.44,
        attachment_jitter=0.46,
        azimuth_variation=0.65,
        # Lower limbs already descend at the collar, then sag and recover at the tips.
        angle=(2.10, 1.99)[form],
        angle_tip=(1.05, 1.13)[form],
        angle_variation=(0.37, 0.30)[form],
        bend=(-1.44, -1.31)[form],
        bend_variation=(0.28, 0.25)[form],
        tip_bend=(2.37, 2.15)[form],
    )
    return conifer_plan(
        seed,
        stem,
        limbs,
        NEEDLE,
        spacing=0.005,
        spread=0.72,
        twig_upward_bias=0.18,
    )
