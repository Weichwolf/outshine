"""Suitability for thin colonization on exposed stone."""

import numpy as np
import shapely

from outshine.geometry.normals import vertex_normals
from outshine.terrain.glacial_blocks import GLACIAL_BLOCK
from outshine.terrain.granodiorite import ROCK_MATERIAL
from outshine.terrain.sandstone import (
    KORBOUS_SANDSTONE_BLOCK,
    SANDSTONE_BLOCK,
    WADI_SANDSTONE_BLOCK,
)
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

STONE_COVER = "stone moss and lichen"
CLAST_COVER = "clast moss and lichen"
CRUST_COVER = "crustose lichen"
ROCK_COLONIES = "exposed stone colonies"
COLONIZATION_MATERIALS = frozenset((STONE_COVER, CLAST_COVER, CRUST_COVER, ROCK_COLONIES))
CLAST_SHELTER_M = 3.0
MOSS_STONE_MOISTURE = 0.70
SHORE_STONE_SUSCEPTIBILITY = {
    "retaining wall": 1.0,
    "bridge limestone": 0.75,
    "arch sandstone": 0.85,
}
SHORE_STONE_SURFACES = {
    name: f"{name} with shore colonization" for name in SHORE_STONE_SUSCEPTIBILITY
}
SHORE_STONE_BASES = {mixed: base for base, mixed in SHORE_STONE_SURFACES.items()}
CRUST_SUSCEPTIBILITY = {
    "bare rock": 0.72,
    ROCK_MATERIAL: 0.73,
    GLACIAL_BLOCK: 0.88,
    SANDSTONE_BLOCK: 0.65,
    KORBOUS_SANDSTONE_BLOCK: 0.57,
    WADI_SANDSTONE_BLOCK: 0.50,
    "summit granite": 0.45,
    "retaining wall": 0.57,
    "bridge limestone": 0.43,
    "arch sandstone": 0.53,
    "bridge structural concrete": 0.32,
}
CRUST_SURFACES = {name: f"{name} with lichen" for name in CRUST_SUSCEPTIBILITY}
CRUST_BASES = {mixed: base for base, mixed in CRUST_SURFACES.items()}
DAMP_STONE_SURFACES = {name: f"{name} with damp colonies" for name in CRUST_SUSCEPTIBILITY}
DAMP_STONE_BASES = {mixed: base for base, mixed in DAMP_STONE_SURFACES.items()}
STONE_BLEND_BASES = CRUST_BASES | DAMP_STONE_BASES | SHORE_STONE_BASES
RETAINING_RUNOFF_SURFACE = SHORE_STONE_SURFACES["retaining wall"]
WALL_RUNOFF = "wall runoff"
RUNOFF_WIDTH_M = 18.4
RUNOFF_DROP_M = 4.8
RUNOFF_WAVE_M = 7.3
RUNOFF_WARP_M = 0.92


def wall_runoff_drop(vertices, faces):
    """Recover the exposed fall below the upper end of each vertical mesh edge."""
    points = np.asarray(vertices)
    faces = np.asarray(faces)
    edges = np.stack((faces, np.roll(faces, -1, axis=1)), axis=-1).reshape(-1, 2)
    a, b = points[edges].transpose(1, 0, 2)
    upright = (np.linalg.norm(a[:, :2] - b[:, :2], axis=1) < 1e-5) & (
        np.abs(a[:, 2] - b[:, 2]) > 1e-3
    )
    crest = np.full(len(points), -np.inf)
    np.maximum.at(
        crest, edges[upright].ravel(), np.repeat(np.maximum(a[upright, 2], b[upright, 2]), 2)
    )
    return np.where(np.isfinite(crest), crest - points[:, 2], RUNOFF_DROP_M).astype("f4")


def shore_stone_weights(shore, source, vertices, susceptibility):
    """Use persistent water contact and elevation above it as habitat proxies."""
    index, owners = shore.coast_segments
    vertices = np.asarray(vertices)
    weights = np.zeros(len(vertices), dtype="f4")
    xy = vertices[:, :2]
    matches, distance = index.query_nearest(
        shapely.points(xy), max_distance=8.0, return_distance=True
    )
    hits, edges = matches
    bodies = owners[edges]
    for number in np.unique(bodies):
        use = bodies == number
        rows = hits[use]
        rise = vertices[rows, 2] - shore.bodies[number].heights(source, xy[rows])
        dry = smoothstep(np.clip((rise + 0.08) / 0.09, 0, 1))
        low = 1 - smoothstep(np.clip((rise - 0.40) / 2.6, 0, 1))
        near = 1 - smoothstep(np.clip((distance[use] - 0.75) / 7.25, 0, 1))
        np.maximum.at(weights, rows, susceptibility * dry * low * near)
    return weights


def stone_cover_weights(source, vertices, faces, water_bodies, susceptibility, seed, moisture):
    """Weight exposed stone colonies by recurring moisture and surface orientation."""
    xy = vertices[:, :2]
    altitude = vertices[:, 2] + source.datum
    # Oblique projections give a vertical face different colonies at each height.
    phase = altitude[:, None] * (source.metres / [111319.49, 111132.0])
    broad = patch_density(source, xy + phase * [0.47, -0.28], seed ^ 0x7B01, scale=1.3)
    local = patch_density(source, xy + phase * [-0.31, 0.61], seed ^ 0xC469, scale=0.36)
    exposed = np.ones(len(xy))
    for body in water_bodies:
        overlap = shapely.intersects_xy(body.footprint, *xy.T)
        if overlap.any():
            rise = vertices[overlap, 2] - body.heights(source, xy[overlap])
            exposed[overlap] = np.minimum(
                exposed[overlap], smoothstep(np.clip(rise / 0.50, 0, 1))
            )
    normal = vertex_normals(vertices, np.asarray(faces))
    polar = normal[:, 1] * np.clip(source.lat / 15.0, -1, 1)
    equator_facing = np.maximum(0, -polar)
    exposure = 0.86 + 0.14 * polar - 0.12 * equator_facing * np.maximum(normal[:, 2], 0)
    signal = 0.67 * broad + 0.33 * local
    patch = smoothstep(np.clip((signal + 0.60 * moisture - 0.55) / 0.54, 0, 1))
    return (susceptibility * exposed * exposure * patch).astype("f4")


def clast_stone_weights(source, vertices, faces, height_at, woodland, seed):
    """Anchor cover to exposed, sheltered facets and their soil contact."""
    xy = vertices[:, :2]
    support = height_at(xy)
    rise = vertices[:, 2] - support
    exposed = np.isfinite(support) & (rise > 0)
    weights = np.zeros(len(vertices), dtype="f4")
    facing = np.clip(vertex_normals(vertices, faces)[exposed, 2], 0, 1)
    near_soil = 1 - smoothstep(np.clip((rise[exposed] - 0.022) / 0.14, 0, 1))
    distance = shapely.distance(shapely.points(xy[exposed]), woodland)
    distance = np.nan_to_num(distance, nan=CLAST_SHELTER_M)
    shelter = 1 - smoothstep(np.clip(distance / CLAST_SHELTER_M, 0, 1))
    patches = patch_density(source, xy[exposed], seed ^ 0x63B1, scale=0.19)
    habitat = (0.10 + 0.90 * shelter) * (0.26 + 0.74 * near_soil)
    weights[exposed] = habitat * (0.66 + 0.34 * facing) * (0.52 + 0.48 * patches)
    return weights
