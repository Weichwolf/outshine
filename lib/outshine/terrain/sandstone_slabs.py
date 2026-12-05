"""Seat observed sandstone caps on solved ground and reserve their contacts."""

from dataclasses import replace
from hashlib import blake2s

import numpy as np
import shapely

from .rock_support import RockField, rock_field_mesh, rock_support
from .sandstone_talus import (
    BLOCK_RIM_VERTICES,
    SOIL_SUPPORT,
    TalusBlock,
    fracture_slab,
    unobstructed_blocks,
)

REACH_M = 185.0
REACH_MARGIN_M = 7.0
RING_HEIGHTS = (0.0, 0.21, 0.47, 0.76, 1.0)


def fit_sandstone_slab(record, source, height_at, clearance, seed):
    lon, lat = record["longitude"], record["latitude"]
    centre = source.metric(lon, lat)[0]
    key = f"{lon:.8f},{lat:.8f}".encode()
    identifier = int.from_bytes(blake2s(key, digest_size=8).digest(), "little")
    rng = np.random.default_rng(identifier ^ seed)
    along, across = record["half_span_m"]
    bearing = np.radians(record["angle_deg"])
    vertices, faces = fracture_slab((along, across, 0.15), bearing, rng)
    rims = vertices[:-2].reshape(len(RING_HEIGHTS), BLOCK_RIM_VERTICES, 3)
    # Keep surface weathering small against the observed plane.
    rounding = 0.23 * (rims[-1, :, 2] - rims[-1, :, 2].mean())
    cap = record["cap_m"] - source.datum
    tops = cap + vertices[:, :2] @ np.asarray(record["grade"])
    tops[-BLOCK_RIM_VERTICES - 2:-2] += rounding
    vertices[:, :2] += centre
    footprint = shapely.MultiPoint(vertices[:, :2]).convex_hull
    if not clearance.covers(footprint):
        return None
    ground = height_at(vertices[:, :2])
    if not np.isfinite(ground).all():
        return None
    relief = tops[-BLOCK_RIM_VERTICES - 2:-2] - ground[-BLOCK_RIM_VERTICES - 2:-2]
    if np.quantile(relief, 0.7) < 0.13:
        return None
    # Each buried ring follows the solved contact without pulling the cap down the slope.
    base = np.minimum(ground - 0.07, tops - 0.23)
    fraction = np.r_[np.repeat(RING_HEIGHTS, BLOCK_RIM_VERTICES), 0.0, 1.0]
    vertices[:, 2] = base + fraction * (tops - base)
    low = float(vertices[:, 2].min())
    high = float(vertices[:, 2].max())
    block = TalusBlock(identifier << 3, (*centre, (low + high) / 2), (along, across, (high - low) / 2))
    return (vertices, faces), footprint, block


def sandstone_slabs(atlas, source, surfaces, eye, seed, *, exclusion) -> RockField | None:
    if atlas is None:
        return None
    extent = (eye + np.array([[-1, -1], [1, 1]]) * (REACH_M + REACH_MARGIN_M)) / source.metres
    extent += (source.lon, source.lat)
    records = tuple(atlas.sandstone_slabs(extent.ravel()))
    if not records:
        return None
    support = rock_support(surfaces, eye, REACH_M + REACH_MARGIN_M, exclusion, materials=SOIL_SUPPORT)
    if support is None:
        return None
    height_at, clearance = support
    fitted = [
        slab for record in records
        if (slab := fit_sandstone_slab(record, source, height_at, clearance, seed)) is not None
    ]
    if not fitted:
        return None
    meshes, footprints, blocks = zip(*fitted, strict=True)
    indices = [
        i for i in unobstructed_blocks(footprints, blocks)
        if np.linalg.norm(np.asarray(blocks[i].centre[:2]) - eye) < REACH_M
    ]
    if not indices:
        return None
    selected = [footprints[i] for i in indices]
    field = rock_field_mesh([meshes[i] for i in indices], shapely.union_all(selected))
    return replace(field, blocks=tuple(blocks[i] for i in indices))
