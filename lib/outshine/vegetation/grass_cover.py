"""Root folded grass blades in the final grass surface."""

from functools import cache, partial

import numpy as np

from outshine.terrain.ground_surface import surface_elevations
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.grass_season import STRAW_BLADES, sward_fields
from outshine.vegetation.plant_sites import scatter_mesh, tile_sites

GRASS_REACH_M = 20.0
FULL_COVER_M = 6.0


@cache
def tuft(*, width=0.014, height_scale=0.67, segments=3):
    vertices, faces = [], []
    for angle, bend, length in (
        (0.0, 0.8, 0.15),
        (2.4, 1.5, 0.115),
        (4.8, 1.85, 0.10),
        (1.2, 1.2, 0.14),
    ):
        mesh = Blade(
            length=length,
            width=width,
            widest=0.28,
            lobes=0,
            base_fill=0.23,
            bend=bend,
            fold=0.38,
            fold_power=1,
            petiole=0,
            twist=0.45,
        ).mesh(segments)
        x, y, z = mesh["vertices"].T
        east = x * np.cos(angle) + z * np.sin(angle)
        north = x * np.sin(angle) - z * np.cos(angle)
        faces.append(mesh["faces"] + sum(map(len, vertices)))
        vertices.append(np.column_stack((east, north, y * height_scale)))
    return np.concatenate(vertices), np.concatenate(faces)


def blades(
    mesh, source, eye, seed, *, exclude=None, snow_depth_m=0.0, density=None,
    seasonal_straw=None,
):
    return rooted_blades(
        partial(surface_elevations, mesh), source, eye, seed,
        exclude=exclude, snow_depth_m=snow_depth_m, density=density, seasonal_straw=seasonal_straw,
    )


def rooted_blades(
    height_at, source, eye, seed, *, exclude=None, snow_depth_m=0.0, density=None,
    seasonal_straw=None, footprint=None,
):
    batches = list(
        tile_sites(
            source, eye[:2], GRASS_REACH_M, seed ^ 3103, density=78, cell_size=2,
            footprint=footprint,
        )
    )
    if not batches:
        return
    xy = np.concatenate([b[0] for b in batches])
    marks = np.concatenate([b[1] for b in batches])
    heights = height_at(xy)
    present = np.isfinite(heights)
    if exclude is not None:
        present &= ~exclude(xy)
    anchor = np.column_stack((xy[present], heights[present] - 0.008))
    marks = marks[present]
    distance = np.linalg.norm(anchor - eye, axis=1)
    weight = np.clip((GRASS_REACH_M - distance) / (GRASS_REACH_M - FULL_COVER_M), 0, 1)
    occupancy = weight**2 * (3 - 2 * weight)
    if density is not None:
        occupancy *= density(anchor[:, :2])
    if seasonal_straw is not None:
        coverage, straw = sward_fields(source, anchor[:, :2], seed, seasonal_straw)
        occupancy *= coverage
        dry = np.mod(17 * marks[:, 1], 1) < straw
    nearby = marks[:, 2] < occupancy
    if not nearby.any():
        return
    anchor, marks = anchor[nearby], marks[nearby]
    azimuth = marks[:, 0] * np.pi * 2
    lon, lat = (np.array([source.lon, source.lat]) + anchor[:, :2] / source.metres).T
    patch = np.sin(91400 * lon + 22800 * lat) * np.sin(27100 * lon - 83200 * lat)
    scale = 0.62 + 0.69 * marks[:, 1] ** 1.4 + 0.15 * patch
    folded = tuft()
    if seasonal_straw is None:
        groups = (
            ("grass blades", marks[:, 1] < 0.83, folded),
            ("grass pale blades", marks[:, 1] >= 0.83, folded),
        )
    else:
        dried = tuft(width=0.007, height_scale=1.28)
        groups = (("grass blades", ~dry[nearby], folded), (STRAW_BLADES, dry[nearby], dried))
    anchor[:, 2] -= snow_depth_m
    for name, group, geometry in groups:
        group &= geometry[0][:, 2].max() * scale > snow_depth_m
        if group.any():
            yield (
                name,
                *scatter_mesh(geometry, anchor[group], azimuth[group], scale[group]),
            )
