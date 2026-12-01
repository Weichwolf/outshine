"""Arching live blades and a skirt of older leaves on Cinnagrostis intermedia."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial

TAXON_ID = "outshine:taxon:wcvp:537366"
GREEN_BLADES = "cinnagrostis blades"
DRY_BLADES = "cinnagrostis straw"
GREEN_RGB = (0.172, 0.206, 0.080)
DRY_RGB = (0.315, 0.241, 0.114)

MATERIALS = {
    GREEN_BLADES: PlantMaterial(GREEN_RGB, 0.84, transmission=0.3),
    DRY_BLADES: PlantMaterial(DRY_RGB, 0.91, transmission=0.18),
}


@cache
def tuft(variant, detailed):
    rng = np.random.default_rng(0xC1A6 + 133 * variant)
    segments = 6 if detailed else 3
    width = (0.0045, 0.0080) if detailed else (0.011, 0.020)
    meshes = (
        (
            GREEN_BLADES,
            arched_blades(
                rng,
                56 if detailed else 12,
                segments,
                width,
                (0.11, 0.34),
                (0.29, 0.67),
                (0.18, 0.58),
            ),
        ),
        (
            DRY_BLADES,
            arched_blades(
                rng,
                47 if detailed else 10,
                segments,
                width,
                (0.20, 0.36),
                (0.22, 0.52),
                (0.56, 0.88),
            ),
        ),
    )
    radius = max(
        np.linalg.norm(points[:, :2], axis=1).max() for _, (points, _) in meshes
    )
    return meshes, radius


def arched_blades(rng, count, segments, width_m, reach_m, rise_m, droop):
    along = np.linspace(0, 1, segments + 1)
    angle = 2.39996 * np.arange(count) + rng.uniform(-0.32, 0.32, count)
    radial = np.column_stack((np.cos(angle), np.sin(angle)))
    tangent = np.column_stack((-radial[:, 1], radial[:, 0]))
    inset = rng.uniform(0.012, 0.045, count)
    reach = rng.uniform(*reach_m, count)
    radius = inset[:, None] + reach[:, None] * along**1.55
    rise = rng.uniform(*rise_m, count)
    sag = rng.uniform(*droop, count)
    height = rise[:, None] * np.sin(1.63 * along) * (1 - sag[:, None] * along**2.6)
    width = rng.uniform(*width_m, count)
    taper = (0.42 + 0.57 * np.sin(np.pi * along**0.54)) * (1 - 0.87 * along**1.75)
    half = width[:, None] * (0.5 * taper)
    centre = radius[..., None] * radial[:, None, :]
    sides = [-1, 0, 1] if segments > 3 else [-1, 1]
    spread = half[..., None] * np.asarray(sides)
    xy = centre[:, :, None, :] + spread[..., None] * tangent[:, None, None, :]
    z = height[:, :, None] - 0.043 + 0.47 * abs(spread)
    vertices = np.concatenate((xy, z[..., None]), axis=-1).reshape(-1, 3)
    indices = np.arange(len(vertices), dtype=np.int32).reshape(
        count, segments + 1, len(sides)
    )
    a, b = indices[:, :-1, :-1], indices[:, :-1, 1:]
    c, d = indices[:, 1:, :-1], indices[:, 1:, 1:]
    faces = np.stack((np.stack((a, b, c), axis=-1), np.stack((b, d, c), axis=-1)))
    return vertices, faces.reshape(-1, 3)
