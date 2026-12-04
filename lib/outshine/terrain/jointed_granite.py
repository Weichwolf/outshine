"""Joint-bounded granite slabs and their smaller weathered fragments."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_sites import stem_reservations
from outshine.water.shore_grade import smoothstep

from .granodiorite import coordinates
from .rock_support import rock_field_mesh, rock_support
from .sandstone_talus import (
    SOIL_SUPPORT,
    TalusBlock,
    daughter_fragments,
    fit_block,
    unobstructed_blocks,
)
from .surface_relief import indexed_boundary_distance

REACH_M = 172.0
FIT_HALO_M = 10.0
GRADE_PROBES_M = np.array(((-1.3, 0), (1.3, 0), (0, -1.3), (0, 1.3)))
GRUS_APRON_REACH_M = 1.48


def granite_grus_apron(footprints, source, eye, seed):
    """Deposit disintegrated rock around the fitted slabs on eligible soil."""
    distance_to_rock = indexed_boundary_distance(footprints.boundary)

    def sample(xy):
        distance = distance_to_rock(xy, GRUS_APRON_REACH_M)
        near = distance < GRUS_APRON_REACH_M
        result = np.zeros(len(xy))
        if near.any():
            patch = patch_density(source, xy[near], seed ^ 0xBD23, scale=0.21)
            width = 0.34 + 1.14 * patch
            edge = 1 - smoothstep(np.clip(distance[near] / width, 0, 1))
            distance_to_eye = np.linalg.norm(xy[near] - eye, axis=1)
            projected = 1 - smoothstep(np.clip((distance_to_eye - 80) / 50, 0, 1))
            result[near] = edge * (0.36 + 0.52 * patch) * projected
        return result

    return sample


def granite_grus_on_rock(source, vertices, height_at, seed):
    """Carry soil and granite grit onto the lower faces at the actual contact."""
    xy = vertices[:, :2]
    support = height_at(xy)
    height = vertices[:, 2] - support
    texture = patch_density(source, xy, seed ^ 0xBD23, scale=0.21)
    depth = 0.022 + 0.126 * texture
    strength = 0.30 + 0.64 * texture
    return (strength * (1 - smoothstep(np.clip(height / depth, 0, 1)))).astype("f4")


def granite_clearance(atlas, source, domain):
    lon, lat = coordinates(source, np.asarray(domain.bounds).reshape(2, 2))
    stems = []
    for record in atlas.recorded_trees((lon[0], lat[0], lon[1], lat[1])):
        diameter = record.dbh_m or ((record.girth_m or 0.0) / np.pi)
        centre = source.metric(record.longitude, record.latitude)[0]
        stems.append(shapely.Point(centre).buffer(max(0.45, 0.76 * diameter)))
    return shapely.union_all((
        stem_reservations(source.features, domain, margin=0.24),
        *stems,
    ))


def jointed_granite(atlas, exposure, source, surfaces, eye, focal, seed, *, exclusion):
    if exposure is None:
        return None
    reach = REACH_M + FIT_HALO_M
    window = shapely.box(*(eye - reach), *(eye + reach))
    domain = exposure.footprint.intersection(window)
    if not domain.area:
        return None
    reserved = shapely.union_all((exclusion, granite_clearance(atlas, source, window)))
    support = rock_support(surfaces, eye, reach, reserved, materials=SOIL_SUPPORT)
    if support is None:
        return None
    height_at, clearance = support
    clearance = clearance.intersection(exposure.footprint)
    if not clearance.area:
        return None
    shapely.prepare(clearance)
    candidates = list(tile_sites(
        source, eye, reach, seed ^ 0xBC3D, density=0.25, cell_size=7.0,
        footprint=clearance,
    ))
    if not candidates:
        return None
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    grouping = patch_density(source, xy, seed ^ 0x5379, scale=2.1)
    exposed = exposure.sample(xy)
    keep = marks[:, 2] < exposed * (0.16 + 1.08 * grouping**1.25)
    xy, marks = xy[keep], marks[keep]
    heights = height_at((xy[:, None] + GRADE_PROBES_M).reshape(-1, 2)).reshape(-1, 4)
    slope = (heights[:, 1::2] - heights[:, ::2]) / 2.6
    usable = np.isfinite(heights).all(axis=1) & (np.linalg.norm(slope, axis=1) < 0.68)
    xy, marks, slope = xy[usable], marks[usable], slope[usable]
    strike = patch_density(source, xy, seed ^ 0xCB71, scale=4.8) * np.pi
    fits, outlines, blocks = [], [], []

    def add(point, radii, yaw, rng, identifier, tilt, *, fragment=False):
        if fragment and 2 * focal * radii[0] < 2.2 * np.linalg.norm(point - eye):
            return False
        rooted = fit_block(
            point, radii, yaw, rng, height_at, clearance, fragment=fragment,
            weathered=True, slope=tilt, centre_lift=0.19 if fragment else 0.14,
        )
        if rooted is not None:
            mesh, outline, centre = rooted
            fits.append(mesh)
            outlines.append(outline)
            blocks.append(TalusBlock(identifier, centre, tuple(map(float, radii))))
        return rooted is not None

    for point, mark, grade, angle in zip(xy, marks, slope, strike, strict=True):
        token = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
        rng = np.random.default_rng(token ^ seed)
        length = 0.58 + 2.12 * mark[1] ** 1.52
        bearing = angle + (np.pi / 2 if mark[0] < 0.47 else 0.0) + rng.uniform(-0.29, 0.29)
        thickness = rng.uniform(0.18, 0.34) if mark[0] > 0.86 else rng.uniform(0.075, 0.18)
        radii = length * np.array((1.0, rng.uniform(0.51, 0.94), thickness))
        if not add(point, radii, bearing, rng, token << 3, 0.86 * grade):
            continue
        # Use the joint direction for the breakdown apron. Fitted slope controls
        # burial but can vary with the terrain tessellation at each camera.
        apron = np.array((np.cos(bearing), np.sin(bearing)))
        for i, (chip, size) in enumerate(daughter_fragments(point, apron, radii, rng), 1):
            identifier = (token << 3) | i
            fragment_rng = np.random.default_rng(identifier ^ seed)
            add(
                chip, size, fragment_rng.uniform(0, np.pi), fragment_rng,
                identifier, grade, fragment=True,
            )
    if not fits:
        return None
    selected = [
        i for i in unobstructed_blocks(outlines, blocks)
        if np.linalg.norm(np.asarray(blocks[i].centre[:2]) - eye) < REACH_M
    ]
    if not selected:
        return None
    field = rock_field_mesh(
        [fits[i] for i in selected], shapely.union_all([outlines[i] for i in selected]),
    )
    deposit = granite_grus_on_rock(source, field.mesh[0], height_at, seed)
    return replace(field, blocks=tuple(blocks[i] for i in selected), blend=deposit)
