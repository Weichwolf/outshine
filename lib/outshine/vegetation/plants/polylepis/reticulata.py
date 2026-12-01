"""Branching, pinnate foliage and exfoliating stems of Polylepis reticulata."""

from dataclasses import replace
from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.woodland_leaves import KITE_FACES

TAXON_ID = "outshine:taxon:wcvp:2952945"
SPECIES = "Polylepis reticulata"
BARK = f"{SPECIES} bark"
FOLIAGE = f"{SPECIES} foliage"
HEIGHTS_M = (5.15, 6.65)
LEAFLET_WIDTH_M = 0.0065


def _bake_bark(noise, fine, grain, patches):
    sheet = noise((3.7, 18.0)) + 0.36 * noise((8, 24))
    exposed = np.tanh(0.88 * noise((13, 7)) + 0.32 * patches)
    curl = np.exp(-((sheet + 0.26 * grain) / 0.24) ** 2)
    curl *= np.clip(0.47 + 0.36 * noise((5, 18)), 0, 1)
    torn = np.clip(-noise((2.4, 4.4)) - 0.48, 0, 1.25)
    tint = 0.88 + 0.28 * exposed + 0.30 * curl - 0.24 * torn + 0.05 * fine
    roughness = 0.86 + 0.068 * curl - 0.037 * exposed
    height = 0.0031 * curl - 0.0016 * torn + 0.00063 * grain
    macro = 0.49 + 0.20 * exposed
    return tint, roughness, height, macro


MATERIALS = {
    BARK: PlantMaterial(
        (0.218, 0.104, 0.051), 0.87,
        detail=BARK,
        detail_scale=(0.64, 2.77, 0.009),
        bake_detail=_bake_bark,
    ),
    FOLIAGE: PlantMaterial(
        (0.064, 0.141, 0.044), 0.81,
        transmission=0.21,
        backface=(0.213, 0.247, 0.147),
    ),
}


def plan(form):
    stem = AxisLevel(
        branches=1,
        length=HEIGHTS_M[form],
        base_radius=(0.089, 0.112)[form],
        tip_radius=0.005,
        bend=(0.64, 0.48)[form],
        bend_variation=0.12,
    )
    limbs = AxisLevel(
        branches=7,
        length=(3.13, 3.39)[form],
        base_radius=0.061,
        tip_radius=0.003,
        radius_parent_ratio=0.72,
        first=(0.17, 0.23)[form],
        last=0.97,
        tip_scale=0.49,
        angle=0.75,
        angle_tip=1.04,
        attachment_jitter=0.49,
        angle_variation=0.36,
        azimuth_variation=1.03,
        bend=0.37,
        bend_variation=0.45,
        upward_bias=0.29,
        length_shape="rounded",
    )
    twigs = AxisLevel(
        branches=15,
        length=0.95,
        base_radius=0.012,
        tip_radius=0.0017,
        radius_parent_ratio=0.52,
        first=0.24,
        last=0.99,
        tip_scale=0.58,
        angle=1.05,
        angle_tip=0.69,
        attachment_jitter=0.36,
        angle_variation=0.43,
        azimuth_variation=1.2,
        bend=0.33,
        bend_variation=0.25,
        upward_bias=0.32,
        length_shape="rounded",
    )
    shoots = replace(
        twigs,
        branches=20,
        length=0.43,
        base_radius=0.0021,
        tip_radius=0.00047,
        radius_parent_ratio=0.50,
        first=0.34,
        last=0.98,
        tip_scale=0.72,
        angle=1.08,
        angle_tip=0.70,
        leaf_first=0.26,
        leaf_internode=0.0087,
        leaf_sky_alignment=0.50,
    )
    blades = tuple(
        Blade(
            length=length,
            width=width,
            widest=0.57,
            lobes=3,
            lobe_depth=0.05,
            bend=0.26,
            fold=0.13,
            petiole=0.005,
        )
        for length, width in ((0.035, 0.027), (0.042, 0.032))
    )
    return PlantPlan((29453, 41867)[form], (stem, limbs, twigs, shoots), blades)


@cache
def pinnate_leaf(blade, variant, segments):
    """Model one terminal leaflet and two lateral pairs on a short rachis."""
    length = blade.length
    vertices = [
        np.array(
            [
                [-0.00038, -blade.petiole, 0],
                [0.00038, -blade.petiole, 0],
                [0.00029, 0.69 * length, 0],
                [-0.00029, 0.69 * length, 0],
            ]
        )
    ]
    faces = [KITE_FACES]
    offset = 4
    lateral = ((0.23, 0.34, 0.58), (0.53, 0.48, 0.97))
    parts = [
        (station, side * angle * np.pi, size)
        for station, angle, size in lateral
        for side in (-1, 1)
    ]
    parts.append((0.65, 0.0, 0.74))
    for station, angle, size in parts:
        leaflet = replace(
            blade,
            length=0.50 * length * size,
            width=0.37 * blade.width * size,
            petiole=0,
            base_fill=0.21,
            twist=0.10 * np.sin(angle + 1.6 * variant),
        ).mesh(segments)
        sine, cosine = np.sin(angle), np.cos(angle)
        rotation = np.array([[cosine, sine, 0], [-sine, cosine, 0], [0, 0, 1]])
        vertices.append(leaflet["vertices"] @ rotation.T + [0, station * length, 0])
        faces.append(leaflet["faces"] + offset)
        offset += len(vertices[-1])
    return {"vertices": np.concatenate(vertices), "faces": np.concatenate(faces)}
