"""Place thin fractured blocks near terrain ledges and broken slopes."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.sources.tiles import covering_tiles
from outshine.vegetation.plant_sites import patch_density, tile_sites

from .rock_support import RockField, rock_field_mesh, rock_support
from .sandstone_talus import (
    BLOCK_RIM_VERTICES,
    SOIL_SUPPORT,
    TalusBlock,
    fracture_slab,
    unobstructed_blocks,
)

REACH_M = 185.0
FIT_HALO_M = 8.0
SITE_ZOOM = 14
RING_HEIGHTS = (0.0, 0.21, 0.47, 0.76, 1.0)
HEADINGS = np.arange(8) * np.pi / 4
DIRECTIONS = np.column_stack((np.cos(HEADINGS), np.sin(HEADINGS)))


def ledge_sites(source, eye, reach, seed):
    """Weight potential slabs by slope breaks in the underlying elevation."""
    longitude, latitude = eye / source.metres + [source.lon, source.lat]
    longitude = (longitude + 180) % 360 - 180
    tiles = covering_tiles(latitude, max(longitude, np.nextafter(-180.0, 0)), reach, SITE_ZOOM)
    rows = list(tile_sites(
        source, eye, reach, seed ^ 0x5A73, density=0.034, cell_size=9, tiles=tiles,
    ))
    if not rows:
        return
    xy, marks = (np.concatenate(parts) for parts in zip(*rows, strict=True))
    centre = source.covered_height(xy)
    nearby = xy[:, None] + 3.0 * DIRECTIONS
    surroundings = xy[:, None] + 12.0 * DIRECTIONS
    near = source.covered_height(nearby.reshape(-1, 2)).reshape(nearby.shape[:2])
    outer = source.covered_height(surroundings.reshape(-1, 2)).reshape(surroundings.shape[:2])
    grade = (near[:, (0, 2)] - near[:, (4, 6)]) / 6
    slope = np.linalg.norm(grade, axis=1)
    # Opposite probes cancel the linear part of the grade on a smooth hillside.
    bend = np.max(np.abs((near[:, :4] + near[:, 4:]) * 0.5 - centre[:, None]), axis=1)
    roughness = np.clip((bend - 0.20) / 0.72, 0, 1)
    relief = np.clip((np.ptp(outer, axis=1) - 1.8) / 3.8, 0, 1)
    patch = patch_density(source, xy, seed ^ 0x7D65, scale=1.75)
    probability = roughness * relief * (0.21 + 1.02 * patch)
    keep = (slope < 0.65) & (marks[:, 2] < probability)
    xy, marks, grade = xy[keep], marks[keep], grade[keep]
    if not len(xy):
        return
    landscape = xy[:, None] + 48.0 * DIRECTIONS
    height = source.covered_height(landscape.reshape(-1, 2)).reshape(landscape.shape[:2])
    # Modest, smooth landforms can have a sharp crest without a source of slabs.
    terrain = np.clip((np.ptp(height, axis=1) - 14.0) / 10.0, 0, 1)
    keep = marks[:, 2] < probability[keep] * terrain
    yield from zip(xy[keep], marks[keep], grade[keep], strict=True)


def fit_ledge_slab(centre, mark, grade, height_at, clearance, seed):
    identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
    rng = np.random.default_rng(identifier ^ seed)
    along = 0.51 + 1.28 * mark[1] ** 0.62
    across = along * rng.uniform(0.48, 0.94)
    strike = np.arctan2(grade[1], grade[0]) + np.pi / 2
    bearing = strike + rng.uniform(-0.8, 0.8)
    vertices, faces = fracture_slab((along, across, 0.15), bearing, rng)
    ground_centre = height_at(centre[None])[0]
    cap = ground_centre + along * rng.uniform(0.16, 0.44)
    bedding = 0.48 * grade + rng.uniform(-0.07, 0.07, 2)
    tops = cap + vertices[:, :2] @ bedding
    top_ring = slice(-BLOCK_RIM_VERTICES - 2, -2)
    weathering = vertices[top_ring, 2]
    tops[top_ring] += 0.32 * (weathering - weathering.mean())
    vertices[:, :2] += centre
    footprint = shapely.MultiPoint(vertices[:, :2]).convex_hull
    if not clearance.covers(footprint):
        return None
    ground = height_at(vertices[:, :2])
    if not np.isfinite(ground).all() or not np.isfinite(cap):
        return None
    if np.quantile(tops[top_ring] - ground[top_ring], 0.65) < 0.12:
        return None
    base = np.minimum(ground - 0.07, tops - 0.23)
    fraction = np.r_[np.repeat(RING_HEIGHTS, BLOCK_RIM_VERTICES), 0.0, 1.0]
    vertices[:, 2] = base + fraction * (tops - base)
    low, high = vertices[:, 2].min(), vertices[:, 2].max()
    block = TalusBlock(identifier << 3, (*centre, (low + high) / 2), (along, across, (high - low) / 2))
    return (vertices, faces), footprint, block


def ledge_slabs(source, surfaces, eye, seed, *, exclusion) -> RockField | None:
    reach = REACH_M + FIT_HALO_M
    sites = tuple(ledge_sites(source, eye, reach, seed))
    if not sites:
        return None
    support = rock_support(surfaces, eye, reach, exclusion, materials=SOIL_SUPPORT)
    if support is None:
        return None
    height_at, clearance = support
    fitted = (
        fit_ledge_slab(centre, mark, grade, height_at, clearance, seed)
        for centre, mark, grade in sites
    )
    fitted = [fit for fit in fitted if fit is not None]
    if not fitted:
        return None
    meshes, footprints, blocks = zip(*fitted, strict=True)
    indices = [
        i for i in unobstructed_blocks(footprints, blocks)
        if np.linalg.norm(np.asarray(blocks[i].centre[:2]) - eye) < REACH_M
    ]
    if not indices:
        return None
    field = rock_field_mesh(
        [meshes[i] for i in indices], shapely.union_all([footprints[i] for i in indices]),
    )
    return replace(field, blocks=tuple(blocks[i] for i in indices))
