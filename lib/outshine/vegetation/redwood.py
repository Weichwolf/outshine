"""Place coast redwoods in mapped old-growth stands."""

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.sequoia.sempervirens import (
    HEIGHT,
    MAX_RADIUS_MULTIPLIER,
    RADIUS,
    REDWOOD_BARK,
    REDWOOD_PROFILE,
    redwood_geometry,
    redwood_stem,
)
from outshine.vegetation.woodland import woodland_surface
from outshine.vegetation.woodland_sites import spaced_sites

OLD_GROWTH_REDWOOD = "REDW-OG:Redwood (SESE)"
STEM_SPACING = 10.4


def redwood_mask(atlas, source, xy):
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    indices, _ = atlas.observed_cells(lat, lon)
    return atlas.observation_mask(indices, (OLD_GROWTH_REDWOOD,))


def redwood_forms(marks):
    return np.searchsorted((0.17, 0.49, 0.83), marks[:, 0])


def redwood_sites(source, domain, reach, seed, evidence, receipts):
    empty = np.empty((0, 2)), np.empty((0, 3))
    if domain is None or domain.is_empty:
        return empty
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * (reach + STEM_SPACING),
            seed ^ 0x18B6,
            density=0.0072,
            cell_size=16,
            receipts=receipts,
        )
    )
    if not candidates:
        return empty
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    valid = np.all(np.abs(xy) < reach + STEM_SPACING, axis=1)
    valid &= shapely.contains_xy(domain, *xy.T)
    xy, marks = xy[valid], marks[valid]
    valid = evidence(xy)
    xy, marks = xy[valid], marks[valid]
    marks[:, 2] = 0.87 + 0.25 * marks[:, 2]
    footprint = MAX_RADIUS_MULTIPLIER * RADIUS[redwood_forms(marks)] * marks[:, 2]
    valid = shapely.distance(shapely.points(xy), domain.boundary) > footprint + 0.12
    xy, marks = xy[valid], marks[valid]
    rank = patch_density(source, xy, seed ^ 0x0F62, scale=0.17)
    keep = spaced_sites(xy, rank, STEM_SPACING)
    keep &= np.all(np.abs(xy) < reach, axis=1)
    return xy[keep], marks[keep]


def redwood_batches(soil, sites, eye, radius, *, eye_route=None):
    xy, marks = sites
    valid = np.all(np.abs(xy) < radius, axis=1)
    xy, marks = xy[valid], marks[valid]
    if not len(xy) or (sampler := woodland_surface(soil)) is None:
        return
    height = sampler.sample(xy).points_enu_m[:, 2]
    valid = np.isfinite(height)
    xy, marks, height = xy[valid], marks[valid], height[valid]
    forms = redwood_forms(marks)
    anchors = np.column_stack((xy, height - 0.12))
    angles = marks[:, 1] * 2 * np.pi
    scales = marks[:, 2]
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    rooted = MeshBuffers()
    placements = np.column_stack((anchors, angles, scales))
    for form in range(len(HEIGHT)):
        nearby = (forms == form) & (distance < 36)
        if nearby.any():
            mesh = redwood_stem(form, True)
            for index in np.flatnonzero(nearby):
                anchor = anchors[index]
                scale = scales[index]
                points, faces = scatter_mesh(
                    mesh,
                    anchor[None],
                    angles[index : index + 1],
                    scales[index : index + 1],
                )
                rise = (points[:, 2] - anchor[2]) / (3 * RADIUS[form] * scale)
                active = rise < 1
                weight = np.clip(1 - rise[active], 0, 1)
                ground = sampler.sample(points[active, :2]).points_enu_m[:, 2]
                delta = np.where(np.isfinite(ground), ground - height[index], 0)
                points[active, 2] += delta * weight**2 * (3 - 2 * weight)
                rooted.add(REDWOOD_BARK, points, faces)
        for detailed, has_stem, selected in (
            (True, False, nearby),
            (True, True, (forms == form) & (distance >= 36) & (distance < 115)),
            (False, True, (forms == form) & (distance >= 115)),
        ):
            if selected.any():
                yield (
                    REDWOOD_PROFILE,
                    form,
                    redwood_geometry(form, detailed, has_stem),
                    placements[selected],
                )
    if rooted:
        yield "rooted redwoods", None, rooted, np.array([[0, 0, 0, 0, 1]])
