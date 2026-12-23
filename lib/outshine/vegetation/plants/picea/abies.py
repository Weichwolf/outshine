"""Whorled branch architecture of Picea abies."""

from functools import cache

import numpy as np
import shapely

from outshine.materials.plant import PlantMaterial, conifer_shoot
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
CROWN = "spruce shoot canopy"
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
MATERIALS[CROWN] = conifer_shoot(MATERIALS[FOLIAGE])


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


def probe_spray_faces(vertices, faces):
    """Regroup paired needle sprays for low-resolution indirect light."""
    if len(faces) < 1024 or len(vertices) != 2 * len(faces) or len(vertices) % 8:
        return faces
    pairs = np.array([[0, 1, 2], [0, 2, 3]])
    offsets = np.arange(0, len(vertices), 4)
    if not np.array_equal(faces, (pairs + offsets[:, None, None]).reshape(-1, 3)):
        return faces

    # Bin whole sprays by their centres. Scale the grid with projected
    # density so the two growth forms keep similar coverage from the side.
    centres = vertices.reshape(-1, 8, 3).mean(axis=1)
    side = round(np.sqrt(len(centres) / 12))
    scale = side / np.maximum(np.ptp(centres, axis=0), 1e-6)
    bins = np.minimum(((centres - centres.min(axis=0)) * scale).astype(int), side - 1)
    _, cells = np.unique(bins @ [1, side, side**2], return_inverse=True)
    groups = np.repeat(cells, 8)
    count = np.bincount(groups)
    origins = np.column_stack([np.bincount(groups, x) for x in vertices.T]) / count[:, None]

    # Pick existing vertices in six directions. Weight alignment by the
    # square root of reach so one long oblique spray cannot win every axis.
    delta = vertices - origins[groups]
    scores = delta / np.sqrt(np.maximum(np.linalg.norm(delta, axis=1), 1e-8))[:, None]
    scores = np.column_stack((scores, -scores))
    best = np.full((len(count), 6), -np.inf)
    np.maximum.at(best, groups, scores)
    rows, axes = np.nonzero(scores == best[groups])
    tips = np.zeros(best.shape, dtype=np.int32)
    np.maximum.at(tips, (groups[rows], axes), rows)

    # A horizontal sheet and alternating upright sheets cover overhead
    # and grazing rays without closing the gaps between occupied cells.
    horizontal = tips[:, [[0, 1, 3], [0, 3, 4]]]
    upright = tips[:, [[2, 0, 5], [2, 5, 3]]]
    upright[1::2] = tips[1::2, [[2, 1, 5], [2, 5, 4]]]
    triangles = np.concatenate((horizontal, upright), axis=1).reshape(-1, 3)
    a, b, c = vertices[triangles].transpose(1, 0, 2)
    return triangles[np.any(np.cross(b - a, c - a), axis=1)]


@cache
def _regional_sprays():
    """All crown variants group the same mature tree's needle sprays."""
    sprays, _ = needle_sprays(spruce_plan(1), 32)
    sprays = sprays.reshape(-1, 8, 3)
    centres = sprays.mean(axis=1)
    azimuth = np.arctan2(centres[:, 1], centres[:, 0])
    height = centres[:, 2]
    fraction = (height - height.min()) / np.ptp(height)
    return sprays, azimuth, fraction


@cache
def regional_crown(variant, compact):
    """Fit crossed foliage lobes to the spatial groups of actual needle sprays."""
    sprays, azimuth, fraction = _regional_sprays()
    tiers, sectors = (6, 3) if compact else (9, 4)
    row = np.minimum((fraction * tiers).astype(int), tiers - 1)
    phase = (row + 0.67 * variant) * 0.38
    column = np.floor((azimuth + phase) * (sectors / (2 * np.pi))).astype(int) % sectors
    group = sectors * row + column
    directions = np.concatenate((np.eye(3), -np.eye(3)))
    triangles = np.array([[2, 1, 5], [2, 5, 4], [2, 0, 5], [2, 5, 3]])
    lobes = []
    for label in np.unique(group):
        points = sprays[group == label].reshape(-1, 3)
        centre = points.mean(axis=0)
        _, axes = np.linalg.eigh(np.cov(points.T))
        low, high = np.quantile((points - centre) @ axes, (0.02, 0.98), axis=0)
        extent = 0.5 * (high - low) * (1.11 if compact else 1.10)
        lobes.append((0.5 * (low + high) + directions * extent) @ axes.T + centre)
    vertices = np.concatenate(lobes)
    vertices[:, :2] *= (0.90, 1.0, 1.11)[variant]
    offsets = 6 * np.arange(len(lobes))
    return vertices, (triangles + offsets[:, None, None]).reshape(-1, 3)


@cache
def projected_crown_area():
    """Mean plan-view foliage area of the unscaled mature crown variants."""
    areas = []
    for variant in range(3):
        vertices, faces = regional_crown(variant, False)
        triangles = shapely.polygons(vertices[faces, :2])
        areas.append(shapely.union_all(triangles[shapely.area(triangles) > 0]).area)
    return float(np.mean(areas))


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
