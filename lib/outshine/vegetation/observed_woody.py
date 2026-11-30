"""Fit surveyed plant prototypes to the solved soil and route clearances."""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.woodland_sites import spaced_sites

OBSERVED_VARIANTS = 4


@dataclass(frozen=True)
class ObservedPlant:
    taxon: str
    profile: str
    units: frozenset[str]
    geometry: Callable
    reach: float
    spacing: float
    candidates_m2: float
    patch_m: float
    fine_reach: float
    salt: int
    scale: tuple[float, float] = (0.65, 1.32)
    burial_m: float = 0.03


def rooted_woody_batches(
    cover, plant, surfaces, eye_xy, halo, xy, marks, *, habitat=None, minimum_fit=None,
    overhang=False, materials=SOIL_MATERIALS,
):
    supported = rooted_open_sites(
        cover,
        surfaces,
        eye_xy,
        halo,
        xy,
        marks,
        materials=materials,
        habitat=habitat,
        overhang=overhang,
    )
    if supported is None:
        return
    xy, marks, heights, clearance = supported
    distance = np.linalg.norm(xy - eye_xy, axis=1)
    variant = np.floor(OBSERVED_VARIANTS * np.mod(17 * marks[:, 0], 1)).astype(int)
    lo, hi = plant.scale
    scale = lo + (hi - lo) * np.mod(11 * marks[:, 0], 1)
    angles = 2 * np.pi * marks[:, 1]
    geometries = {
        v: tuple(plant.geometry(int(v), high) for high in (False, True))
        for v in np.unique(variant)
    }
    radii = {v: max(radius for _, radius in lods) for v, lods in geometries.items()}
    radius = np.array([radii[v] for v in variant])
    fits = clearance > radius * scale + 0.09
    if minimum_fit is not None:
        fitted_scale = np.minimum(scale, (clearance - 0.09) / radius)
        fits = fitted_scale >= minimum_fit * scale
        scale = fitted_scale
    fine = distance < plant.fine_reach * scale
    candidates = np.flatnonzero(fits)
    chosen = candidates[
        spaced_sites(xy[candidates], marks[candidates, 0], plant.spacing)
    ]
    visible = np.zeros(len(xy), dtype=bool)
    visible[chosen] = distance[chosen] < plant.reach
    for v, lods in geometries.items():
        for lod, (meshes, _) in enumerate(lods):
            group = visible & (variant == v) & (fine == bool(lod))
            if group.any():
                yield (
                    plant.profile,
                    int(2 * v + lod),
                    meshes,
                    np.column_stack(
                        (
                            xy[group],
                            heights[group] - plant.burial_m,
                            angles[group],
                            scale[group],
                        )
                    ),
                )
