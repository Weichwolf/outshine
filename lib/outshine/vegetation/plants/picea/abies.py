"""Whorled branch architecture of Picea abies."""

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
from outshine.vegetation.montane_trees import needle_sprays
from outshine.vegetation.needle_sprays import sample_needles, twig_sprays

TAXON_ID = "outshine:taxon:wcvp:380406"
SPECIES = "spruce"
FOLIAGE = "spruce foliage"
BARK = "spruce bark"

HEIGHTS_M = (4.8, 11.1)
NEEDLE_SPACING_M = 0.0024
NEEDLE_LENGTH_M = 0.019
NEEDLE_RADIUS_M = 0.00062


def _bake_bark(noise, fine, grain, patches):
    plates = noise((5.4, 4.0)) + 0.42 * noise((12, 8))
    lifted = np.clip(0.55 + 0.77 * plates, 0, 1)
    rims = np.exp(-(((plates + 0.13) / 0.30) ** 2))
    tint = 0.74 + 0.42 * lifted - 0.28 * rims + 0.19 * patches + 0.044 * fine
    roughness = 0.91 + 0.021 * grain + 0.030 * rims
    height = 0.0048 * lifted - 0.0028 * rims + 0.00062 * fine
    macro = 0.5 + 0.15 * patches
    return tint, roughness, height, macro


MATERIALS = {
    BARK: PlantMaterial((0.078, 0.054, 0.038), 0.91, detail=BARK, bake_detail=_bake_bark),
    FOLIAGE: PlantMaterial((0.049, 0.121, 0.032), 0.6, transmission=0.17),
}


def foliage_step(form, scale, horizontal_m, eye_above_root_m, focal_pixels):
    height = HEIGHTS_M[form] * scale
    vertical_gap = max(
        (0.11, 0.19)[form] * height - eye_above_root_m,
        eye_above_root_m - height,
        0,
    )
    radius = (1.35, 3.05)[form] * scale
    distance = np.hypot(max(0, horizontal_m - radius), vertical_gap)
    projected = NEEDLE_LENGTH_M * scale * focal_pixels / max(1, distance)
    if projected >= 4.5:
        return 1
    if projected >= 1.65:
        return 4
    return 16 if projected >= 0.52 else 32


def foliage_mesh(plant, step):
    if step == 1:
        sprays, faces = twig_sprays(plant, 0.105, 4, 9, 0.060, end_span_m=0.030)
        mesh = plant.needles[0].mesh(2, 4, axial_sampling="profile")
        points, detail = sample_needles(plant, 40, mesh["vertices"], mesh["faces"])
        return np.vstack((sprays, points)), np.vstack((faces, detail + len(sprays)))
    if step == 4:
        return twig_sprays(plant, 0.15, 3, 5, 0.085, end_span_m=0.043)
    if step == 16:
        return twig_sprays(plant, 0.22, 3, 4, 0.076, end_span_m=0.043)
    return needle_sprays(plant, step)


@cache
def regional_crown(variant, compact):
    """Keep whorl openings and drooping skirt tips at regional screen sizes."""
    sprays, _ = needle_sprays(spruce_plan(1), 32)
    base, top = sprays[:, 2].min(), sprays[:, 2].max()
    height = top - base
    fraction = (sprays[:, 2] - base) / height
    radii = np.linalg.norm(sprays[:, :2], axis=1)
    if compact:
        levels = np.array((0.09, 0.22, 0.36, 0.52, 0.68, 0.83))
        whorls = np.array((0.94, 0.68, 1.0, 0.70, 0.93, 0.76))
        sides = 6
    else:
        levels = np.array((0.07, 0.17, 0.27, 0.38, 0.50, 0.62, 0.73, 0.84, 0.92))
        whorls = np.array((0.88, 1.00, 0.62, 0.98, 0.72, 0.94, 0.70, 0.93, 0.78))
        sides = 8
    rng = np.random.default_rng(0xAC49 + variant)
    levels += rng.uniform(-0.027, 0.027, len(levels))
    profile = np.array([
        np.quantile(radii[np.abs(fraction - level) < 0.11], 0.88)
        for level in levels
    ])
    # The widest tips are slightly lower than the inner branchlets in the lower crown.
    angles = np.arange(sides) * (2 * np.pi / sides)
    azimuth = angles + rng.uniform(-0.15, 0.15, (len(levels), sides))
    spread = rng.uniform(0.79, 1.13, azimuth.shape)
    radius = profile[:, None] * whorls[:, None] * spread * (0.91, 1.03, 1.11)[variant]
    rise = levels[:, None] - 0.12 * (0.64 - levels[:, None]) * (spread - 0.90)
    rise += rng.uniform(-0.014, 0.014, azimuth.shape)
    lean = (levels**2 * rng.uniform(-0.42, 0.42, (2, 1))).T
    rings = np.stack((
        radius * np.cos(azimuth) + lean[:, 0, None],
        radius * np.sin(azimuth) + lean[:, 1, None],
        base + height * rise,
    ), axis=-1)
    vertices = np.vstack((rings.reshape(-1, 3), (0, 0, base), (*lean[-1], top)))
    indices = np.arange(rings.size // 3).reshape(-1, sides)
    around = np.roll(indices, -1, axis=1)
    sides_a = np.stack((indices[:-1], around[:-1], indices[1:]), axis=-1)
    sides_b = np.stack((around[:-1], around[1:], indices[1:]), axis=-1)
    bottom, top = np.broadcast_to(np.array([len(vertices) - 2, len(vertices) - 1])[:, None], (2, sides))
    return vertices, np.vstack((
        sides_a.reshape(-1, 3),
        sides_b.reshape(-1, 3),
        np.column_stack((bottom, around[0], indices[0])),
        np.column_stack((top, indices[-1], around[-1])),
    ))


def spruce_plan(form):
    trunk = AxisLevel(
        1,
        HEIGHTS_M[form],
        (0.063, 0.172)[form],
        0.009,
        bend=0.075,
        bend_variation=0.045,
    )
    branches = AxisLevel(
        (36, 55)[form],
        (1.22, 2.95)[form],
        (0.021, 0.047)[form],
        0.004,
        whorl_size=(4, 5)[form],
        first=(0.13, 0.25)[form],
        last=0.97,
        tip_scale=0.14,
        radius_parent_ratio=0.47,
        attachment_jitter=0.23,
        azimuth_variation=0.41,
        angle=(1.57, 1.86)[form],
        angle_tip=(0.97, 1.06)[form],
        angle_variation=0.16,
        bend=0.21,
        bend_variation=0.12,
    )
    twigs = AxisLevel(
        (11, 15)[form],
        (0.34, 0.66)[form],
        0.0048,
        0.0010,
        first=0.14,
        last=0.98,
        tip_scale=0.26,
        radius_parent_ratio=0.52,
        attachment_jitter=0.25,
        azimuth_variation=0.75,
        angle=1.19,
        angle_tip=0.59,
        bend=0.15,
    )
    shoots = AxisLevel(
        4,
        (0.14, 0.18)[form],
        0.0016,
        0.00042,
        first=0.19,
        last=0.91,
        tip_scale=0.43,
        radius_parent_ratio=0.50,
        attachment_jitter=0.28,
        azimuth_variation=1.04,
        angle=0.88,
        angle_tip=0.64,
        bend=0.19,
    )
    pattern = NeedlePattern(spacing=NEEDLE_SPACING_M, group_size=1, short_length=0.0005)
    wood = PlantPlan(2941 + 83 * form, (trunk, branches, twigs, shoots), ())
    branch_pattern = NeedlePattern(
        spacing=NEEDLE_SPACING_M, group_size=1, first=0.30, short_length=0.0005,
    )
    return NeedledPlant(
        wood, (None, branch_pattern, pattern, pattern),
        (Needle(length=NEEDLE_LENGTH_M, radius=NEEDLE_RADIUS_M, section="rhombus"),),
    )
