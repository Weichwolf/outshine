"""Fit evidenced weathered volcanic fragments along natural footpath verges."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.rock_support import RockField, rock_field_mesh, rock_support
from outshine.terrain.sandstone_talus import (
    SOIL_SUPPORT,
    TalusBlock,
    fit_block,
    unobstructed_blocks,
)
from outshine.terrain.stone_cover import CLAST_SHELTER_M, clast_stone_weights
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites

VOLCANIC_VERGE = "weathered volcanic"
VERGE_STONE = "weathered volcanic clast"
STONE_REACH_M = 35.0
STONE_HALO_M = 1.5
VERGE_WIDTH_FROM_AXIS_M = 3.6


@dataclass(frozen=True, kw_only=True)
class VergeRockField(RockField):
    colonization: np.ndarray


def verge_sites(source, eye, trails, seed):
    sites = list(
        tile_sites(
            source,
            eye,
            STONE_REACH_M + STONE_HALO_M,
            seed ^ 0x4B7D,
            density=1.35,
            cell_size=4,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    points = shapely.points(xy)
    strength = np.zeros(len(xy))
    for trail in trails:
        path_distance = shapely.distance(points, trail.axis)
        along = np.clip(
            (trail.reach_m - shapely.distance(points, trail.anchor)) / 6.0, 0, 1
        )
        across = np.clip((VERGE_WIDTH_FROM_AXIS_M - path_distance) / 1.65, 0, 1)
        strength = np.maximum(strength, along * across)
    deposits = patch_density(source, xy, seed ^ 0x7D38, scale=0.45)
    keep = marks[:, 2] < strength * (0.13 + 0.76 * deposits**1.5)
    yield from zip(xy[keep], marks[keep], strict=True)


def trail_stones(source, surfaces, eye, trails, seed, *, exclusion=None):
    trails = tuple(trail for trail in trails if trail.verge_rock == VOLCANIC_VERGE)
    if not trails:
        return None
    reach = STONE_REACH_M + STONE_HALO_M
    reserved = planting_surface(surfaces, eye, ("water", "foundation"), reach=reach)
    if reserved is not None:
        protected = mesh_footprint(reserved)
        exclusion = protected if exclusion is None else exclusion.union(protected)
    support = rock_support(surfaces, eye, reach, exclusion, materials=SOIL_SUPPORT)
    if support is None:
        return None
    height_at, clearance = support
    shapely.prepare(clearance)
    woodland = planting_surface(
        surfaces, eye, ("forest floor",), reach=reach + CLAST_SHELTER_M
    )
    wood = mesh_footprint(woodland) if woodland is not None else shapely.Polygon()
    meshes, outlines, blocks, visible = [], [], [], []
    for xy, mark in verge_sites(source, eye, trails, seed):
        point = shapely.Point(xy)
        if not clearance.contains(point):
            continue
        identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
        rng = np.random.default_rng(identifier ^ seed ^ 0x82F3)
        shelter = (
            0.0
            if wood.is_empty
            else np.clip(1 - wood.distance(point) / CLAST_SHELTER_M, 0, 1)
        )
        length = 0.052 + (0.158 + 0.135 * shelter) * mark[1] ** 2.1
        radii = length * np.array(
            (1.0, rng.uniform(0.53, 0.97), rng.uniform(0.23, 0.53))
        )
        fragment = length < 0.125
        rock = fit_block(
            xy,
            radii,
            rng.uniform(0, np.pi),
            rng,
            height_at,
            clearance,
            fragment=fragment,
            irregular=True,
            weathered=True,
            centre_lift=-0.16,
        )
        if rock is None:
            continue
        mesh, outline, centre = rock
        meshes.append(mesh)
        outlines.append(outline)
        blocks.append(
            TalusBlock((identifier << 3) | int(fragment), centre, tuple(radii))
        )
        visible.append(np.linalg.norm(xy - eye) < STONE_REACH_M)
    if not blocks:
        return None
    selected = [i for i in unobstructed_blocks(outlines, blocks) if visible[i]]
    if not selected:
        return None
    footprint = shapely.union_all([outlines[i] for i in selected])
    mesh = rock_field_mesh([meshes[i] for i in selected], footprint).mesh
    colonization = clast_stone_weights(source, *mesh, height_at, wood, seed)
    return VergeRockField(
        mesh, footprint, tuple(blocks[i] for i in selected), colonization=colonization
    )
