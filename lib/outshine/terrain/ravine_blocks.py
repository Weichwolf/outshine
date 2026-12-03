"""Weathered granite blocks beside mapped open channels on solved ground."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.water.connected_water import is_open_waterway
from outshine.water.shore_grade import smoothstep

from .rock_support import rock_field_mesh, rock_support
from .sandstone_talus import SOIL_SUPPORT, TalusBlock, fit_block, unobstructed_blocks

RAVINE_GRANITE_FORM = "granitic ravine"
RAVINE_GRANITE = "ravine granite block"
REACH_M = 94.0
BANK_REACH_M = 21.0
AXIS_CLEARANCE_M = 2.2
FIT_HALO_M = 5.0


def ravine_blocks(atlas, source, surfaces, eye, seed, *, water, exclusion=None):
    units = atlas.geology_forms.get(RAVINE_GRANITE_FORM, ()) if atlas is not None else ()
    if not units:
        return None
    query = shapely.box(*(eye - REACH_M - FIT_HALO_M), *(eye + REACH_M + FIT_HALO_M))
    neighborhood = query.buffer(BANK_REACH_M)
    axes = shapely.union_all([
        geometry for name, geometry, tags in source.features
        if name == "waterway" and is_open_waterway(tags)
        and shapely.intersects(geometry, neighborhood)
    ])
    if axes.is_empty:
        return None
    # Unfitted linework still reserves a central strip. Solved water can widen it.
    channel = axes.buffer(AXIS_CLEARANCE_M)
    protected = shapely.union_all([
        channel, *(body.footprint for body in water if body.footprint.intersects(query)),
        *(() if exclusion is None else (exclusion,)),
    ])
    support = rock_support(
        surfaces, eye, REACH_M + FIT_HALO_M, protected, materials=SOIL_SUPPORT,
    )
    if support is None:
        return None
    height_at, clearance = support
    banks = axes.buffer(BANK_REACH_M).intersection(clearance)
    if not banks.area:
        return None
    sites = list(tile_sites(
        source, eye, REACH_M + FIT_HALO_M, seed ^ 0x567B,
        density=0.24, cell_size=5, footprint=banks,
    ))
    if not sites:
        return None
    xy, marks = (np.concatenate(parts) for parts in zip(*sites, strict=True))
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    granite = np.isin(atlas.geology_cells(lat, lon), units)
    distance = shapely.distance(shapely.points(xy), axes)
    bank = 1.0 - smoothstep(np.clip((distance - 4.0) / (BANK_REACH_M - 4.0), 0, 1))
    clusters = patch_density(source, xy, seed ^ 0xDC31, scale=2.1)
    keep = granite & (marks[:, 2] < bank * (0.19 + 0.81 * clusters**1.35))
    xy, marks = xy[keep], marks[keep]
    if not len(xy):
        return None

    probes = np.array([[1.2, 0], [-1.2, 0], [0, 1.2], [0, -1.2]])
    samples = height_at((xy[:, None, :] + probes).reshape(-1, 2)).reshape(-1, 4)
    stable = np.isfinite(samples).all(axis=1)
    slopes = (samples[stable, ::2] - samples[stable, 1::2]) / 2.4
    grades = np.linalg.norm(slopes, axis=1)
    meshes, outlines, blocks = [], [], []
    for point, mark, slope, grade in zip(xy[stable], marks[stable], slopes, grades, strict=True):
        if grade > 1.25:
            continue
        identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
        rng = np.random.default_rng(identifier ^ seed)
        fragment = mark[0] > 0.42
        size = (
            0.09 + 0.34 * mark[1] ** 2.2 if fragment
            else 0.30 + 1.42 * mark[1] ** 1.6
        )
        radii = size * np.array([1.0, rng.uniform(0.63, 1.00), rng.uniform(0.53, 0.86)])
        tilt = slope * min(0.65, 0.39 / max(grade, 1e-6))
        fitted = fit_block(
            point, radii, rng.uniform(0, np.pi), rng, height_at, clearance,
            fragment=fragment, irregular=True, weathered=True, slope=tilt,
        )
        if fitted is not None:
            mesh, outline, centre = fitted
            meshes.append(mesh)
            outlines.append(outline)
            blocks.append(TalusBlock((identifier << 3) | int(fragment), centre, tuple(radii)))
    if not blocks:
        return None
    selected = [
        i for i in unobstructed_blocks(outlines, blocks)
        if np.linalg.norm(np.asarray(blocks[i].centre[:2]) - eye) < REACH_M
    ]
    if not selected:
        return None
    field = rock_field_mesh(
        [meshes[i] for i in selected], shapely.union_all([outlines[i] for i in selected]),
    )
    return replace(field, blocks=tuple(blocks[i] for i in selected))
