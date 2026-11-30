"""Place weathered granodiorite blocks on evidenced glacial terrain."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_sites import spaced_sites

from .rock_support import rock_field_mesh, rock_support
from .sandstone_talus import SOIL_SUPPORT, TalusBlock, fit_block, unobstructed_blocks

LETTERFRACK_GRANODIORITE = "letterfrack-granodiorite"
GLACIAL_BLOCK = "glacial granodiorite block"
LARGE_REACH_M = 118.0
SMALL_REACH_M = 47.0
PLACEMENT_HALO_M = 5.0
OUTCROP_MARGIN_M = 4.0


def mapped_outcrop(atlas, source, eye):
    records = getattr(atlas, "rock_outcrops", None)
    if records is None:
        return None
    reach = LARGE_REACH_M + PLACEMENT_HALO_M + OUTCROP_MARGIN_M
    limits = eye + np.array([[-reach, -reach], [reach, reach]])
    bounds = limits / source.metres + (source.lon, source.lat)
    region = shapely.box(*bounds.ravel())
    areas = [
        shapely.transform(area.intersection(region), lambda xy: source.metric(*xy.T))
        for profile, area in records(region)
        if profile == LETTERFRACK_GRANODIORITE and area.intersects(region)
    ]
    if not areas:
        return None
    outcrop = shapely.union_all(areas)
    return outcrop if outcrop.area > 0 else None


def candidate_blocks(source, eye, outcrop, seed, *, large):
    reach = LARGE_REACH_M if large else SMALL_REACH_M
    sites = list(
        tile_sites(
            source,
            eye,
            reach + PLACEMENT_HALO_M,
            seed ^ (0x1BE8 if large else 0x4A73),
            density=0.037 if large else 0.125,
            cell_size=6,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    distance = shapely.distance(outcrop, shapely.points(xy))
    adjacent = np.clip(1 - distance / OUTCROP_MARGIN_M, 0, 1)
    clumps = patch_density(source, xy, seed ^ 0x186D, scale=2.8 if large else 0.94)
    probability = adjacent**2 * (0.23 + 0.73 * clumps**1.7)
    keep = marks[:, 2] < probability
    xy, marks = xy[keep], marks[keep]
    if large and len(xy):
        keep = spaced_sites(xy, marks[:, 0], 3.5)
        xy, marks = xy[keep], marks[keep]
    for point, mark in zip(xy, marks, strict=True):
        identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
        rng = np.random.default_rng(identifier ^ seed)
        if large:
            length = 0.29 + 1.18 * mark[1] ** 1.8
            thickness = rng.uniform(0.48, 0.80)
        else:
            length = 0.065 + 0.26 * mark[1] ** 2.2
            thickness = rng.uniform(0.37, 0.67)
        radii = length * np.array([1.0, rng.uniform(0.62, 0.99), thickness])
        yield point, radii, rng.uniform(0, np.pi), rng, identifier, reach


def glacial_blocks(atlas, source, surfaces, eye, seed, *, exclusion=None):
    outcrop = mapped_outcrop(atlas, source, eye)
    if outcrop is None:
        return None
    reserved = [body.footprint for body in surfaces.shore.bodies]
    if exclusion is not None:
        reserved.append(exclusion)
    support = rock_support(
        surfaces,
        eye,
        LARGE_REACH_M + PLACEMENT_HALO_M,
        shapely.union_all(reserved),
        materials=(*SOIL_SUPPORT, "wetland"),
    )
    if support is None:
        return None
    height_at, clearance = support
    meshes, outlines, blocks, visible = [], [], [], []
    for large in (True, False):
        for point, radii, yaw, rng, identifier, reach in candidate_blocks(
            source, eye, outcrop, seed, large=large
        ):
            fitted = fit_block(
                point,
                radii,
                yaw,
                rng,
                height_at,
                clearance,
                fragment=not large,
                irregular=True,
                weathered=True,
            )
            if fitted is None:
                continue
            mesh, footprint, centre = fitted
            meshes.append(mesh)
            outlines.append(footprint)
            blocks.append(
                TalusBlock((identifier << 3) | int(not large), centre, tuple(radii))
            )
            visible.append(np.linalg.norm(point - eye) < reach)
    if not meshes:
        return None
    selected = [i for i in unobstructed_blocks(outlines, blocks) if visible[i]]
    if not selected:
        return None
    field = rock_field_mesh(
        [meshes[i] for i in selected],
        shapely.union_all([outlines[i] for i in selected]),
    )
    return replace(field, blocks=tuple(blocks[i] for i in selected))
