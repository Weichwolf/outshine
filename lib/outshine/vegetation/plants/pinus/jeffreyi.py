"""Open montane crowns and grouped needles of Pinus jeffreyi."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)
from outshine.vegetation.coastal_conifer import crown_distance
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.needle_sprays import twig_sprays

from ._needles import plan_needles

TAXON_ID = "outshine:taxon:wcvp:379708"
SPECIES = "Jeffrey pine"
BARK = f"{SPECIES} bark"
LEAVES = f"{SPECIES} foliage"
FORM_COUNT = 4
HEIGHTS_M = (12.2, 17.5, 20.6, 23.5)
LEAF_AREA_RATIO = 1.0
NEEDLE = Needle(length=0.174, radius=0.00095, aspect=0.62)
SPRAY_WIDTH_M = 0.43
REGIONAL_SPRAY_COUNT = 20
REGIONAL_SPRAY_FILL = (1.24, 1.18, 1.06, 0.98)
SPRAY_TIPS = np.vstack((np.eye(3), -np.eye(3)))
SPRAY_FACES = np.array(
    [[0, 1, 3], [3, 1, 4], [0, 2, 3], [3, 2, 5], [1, 2, 4], [4, 2, 5]]
)
FASCICLES = NeedlePattern(
    spacing=0.021, group_size=3, first=0.32, pitch=0.58, spread=0.28,
    short_length=0.006, scale_variation=0.24,
)


def bark_detail(noise, fine, grain, patches):
    plates = noise((14.6, 9.5)) + 0.38 * noise((36, 19))
    fissures = np.exp(-((plates / 0.19) ** 2))
    height = 0.012 * np.tanh(0.90 * abs(plates)) - 0.0060 * fissures + 0.0017 * fine
    tint = 0.96 + 0.13 * plates - 0.27 * fissures + 0.12 * patches + 0.035 * grain
    return tint, 0.87 + 0.08 * fissures, height, 0.53 + 0.13 * patches


MATERIALS = {
    BARK: PlantMaterial(
        (0.169, 0.107, 0.074), 0.91, detail=BARK, bake_detail=bark_detail,
        detail_seed=1708, relief=0.70,
    ),
    LEAVES: PlantMaterial((0.068, 0.108, 0.055), 0.75, transmission=0.15),
}


def foliage_step(plant, scale, horizontal_m, eye_above_root_m, focal_pixels, *, width_scale=1.0):
    distance = crown_distance(
        plant, scale, horizontal_m, eye_above_root_m, width_scale=width_scale,
    )
    pixels = NEEDLE.length * scale * max(1, width_scale) * focal_pixels / np.maximum(1, distance)
    return (128, 32, 16, 4, 2)[np.searchsorted((0.55, 1.10, 2.80, 6.0), np.max(pixels))]


def foliage_mesh(plant, step):
    if step <= 2:
        return plan_needles(plant, stride=2)
    if step < 16:
        return twig_sprays(plant, 0.20, 2, 4, 0.13, end_span_m=0.18)
    if step < 32:
        return twig_sprays(plant, 0.34, 2, 3, 0.20, end_span_m=0.18)
    if step >= 512:
        return regional_foliage_mesh(plant)
    return needle_sprays(plant, step, spray_width=SPRAY_WIDTH_M, cross_width=0.72)


@cache
def regional_foliage_mesh(plant):
    vertices, faces = needle_sprays(plant, 32, spray_width=SPRAY_WIDTH_M, cross_width=0.72)
    sprays = vertices.reshape(-1, 8, 3)
    if len(sprays) <= REGIONAL_SPRAY_COUNT:
        return vertices, faces
    centres = sprays.mean(axis=1)

    def spread(group):
        return len(group) * np.var(centres[group], axis=0)

    # Split the broadest groups first so the planes follow nearby needle sprays.
    groups = [np.arange(len(sprays))]
    for _ in range(REGIONAL_SPRAY_COUNT - 1):
        index = max(range(len(groups)), key=lambda i: spread(groups[i]).sum())
        group = groups.pop(index)
        axis = spread(group).argmax()
        order = np.argsort(centres[group, axis], kind="stable")
        groups.extend(np.array_split(group[order], 2))

    # The widest mature crowns need narrower planes to retain their open tiers.
    fill = np.interp(plant.wood.levels[0].length, HEIGHTS_M, REGIONAL_SPRAY_FILL)
    lobes = []
    for group in groups:
        points = sprays[group].reshape(-1, 3)
        mean = points.mean(axis=0)
        _, axes = np.linalg.eigh(np.cov(points.T))
        low, high = np.quantile((points - mean) @ axes, (0.03, 0.97), axis=0)
        centre = (high + low) * 0.5
        extent = (high - low) * (0.5 * fill)
        lobes.append((centre + SPRAY_TIPS * extent) @ axes.T + mean)
    offsets = 6 * np.arange(len(lobes))
    return np.concatenate(lobes), (SPRAY_FACES + offsets[:, None, None]).reshape(-1, 3)


@cache
def plan(form):
    seed = 379708 + 1477 * form
    count = (28, 34, 37, 33)[form]
    branch_lengths = np.random.default_rng(seed).uniform(0.53, 1.0, count)
    stem = AxisLevel(
        1, HEIGHTS_M[form], (0.245, 0.37, 0.49, 0.58)[form],
        0.013, bend=(0.09, 0.065, 0.14, 0.11)[form], bend_variation=0.047,
    )
    limbs = AxisLevel(
        count, (2.9, 4.2, 5.0, 4.85)[form], (0.043, 0.061, 0.084, 0.088)[form],
        0.0076, whorl_size=4, first=(0.31, 0.43, 0.51, 0.57)[form], last=0.97,
        radius_parent_ratio=0.52, tip_scale=(0.30, 0.40, 0.56, 0.53)[form],
        length_shape="rounded", length_scales=tuple(branch_lengths),
        angle=(1.53, 1.58, 1.68, 1.72)[form], angle_tip=0.92, angle_variation=0.31,
        bend=-0.83, tip_bend=1.25, bend_variation=0.28,
        attachment_jitter=0.42, azimuth_variation=0.55,
    )
    twigs = AxisLevel(
        12, (0.67, 0.86, 1.08, 1.14)[form], 0.012, 0.0012,
        first=0.28, last=0.98, length_shape="rounded", tip_scale=0.66,
        radius_parent_ratio=0.56, angle=1.03, angle_tip=0.49, angle_variation=0.34,
        bend=0.31, bend_variation=0.24, upward_bias=0.23,
        azimuth_variation=0.74, attachment_jitter=0.40,
    )
    shoots = AxisLevel(
        5, 0.28, 0.0035, 0.00055, first=0.41, last=0.97, tip_scale=0.75,
        radius_parent_ratio=0.60, angle=0.79, angle_variation=0.23,
        bend=0.20, upward_bias=0.21, attachment_jitter=0.29,
    )
    return NeedledPlant(
        PlantPlan(seed, (stem, limbs, twigs, shoots), ()),
        (None, None, FASCICLES, FASCICLES),
        (NEEDLE,),
    )
