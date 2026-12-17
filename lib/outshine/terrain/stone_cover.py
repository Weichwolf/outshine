"""Suitability for thin colonization on exposed stone."""

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from outshine.geometry.normals import vertex_normals
from outshine.terrain.glacial_blocks import GLACIAL_BLOCK
from outshine.terrain.granodiorite import ROCK_MATERIAL
from outshine.terrain.mineral_surfaces import WEATHERED_GRANITE
from outshine.terrain.ravine_blocks import RAVINE_GRANITE
from outshine.terrain.sandstone import (
    KORBOUS_SANDSTONE_BLOCK,
    PALE_QUARTZ_DETAIL,
    SANDSTONE_BLOCK,
    WADI_SANDSTONE_BLOCK,
)
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

STONE_COVER = "stone moss and lichen"
CLAST_COVER = "clast moss and lichen"
CRUST_COVER = "crustose lichen"
ROCK_COLONIES = "exposed stone colonies"
WALL_WATERLINE_FILM = "waterline film"
COLONIZATION_MATERIALS = frozenset((
    STONE_COVER, CLAST_COVER, CRUST_COVER, ROCK_COLONIES, WALL_WATERLINE_FILM,
))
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
    RAVINE_GRANITE: 0.84,
    WEATHERED_GRANITE: 0.67,
    GLACIAL_BLOCK: 0.88,
    SANDSTONE_BLOCK: 0.65,
    PALE_QUARTZ_DETAIL: 0.75,
    KORBOUS_SANDSTONE_BLOCK: 0.57,
    WADI_SANDSTONE_BLOCK: 0.50,
    "summit granite": 0.45,
    "bank sandstone": 0.53,
    "bank sandstone ochre": 0.53,
    "bank concrete": 0.32,
    "bank coping": 0.43,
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
WALL_DEPOSIT_RGB = (0.42, 0.39, 0.32)
RUNOFF_WIDTH_M = 18.4
RUNOFF_DROP_M = 4.8
RUNOFF_WAVE_M = 7.3
RUNOFF_WARP_M = 0.92


def wall_columns(vertices, faces):
    """Resolve the top and base of each connected vertical mesh column."""
    points = np.asarray(vertices)
    faces = np.asarray(faces)
    edges = np.stack((faces, np.roll(faces, -1, axis=1)), axis=-1).reshape(-1, 2)
    a, b = points[edges].transpose(1, 0, 2)
    upright = (np.linalg.norm(a[:, :2] - b[:, :2], axis=1) < 1e-5) & (
        np.abs(a[:, 2] - b[:, 2]) > 1e-3
    )
    row, column = edges[upright].T
    size = (len(points), len(points))
    links = coo_matrix((np.ones(len(row), dtype="i1"), (row, column)), shape=size)
    count, owners = connected_components(links, directed=False)
    bottom = np.full(count, np.inf)
    top = np.full(count, -np.inf)
    np.minimum.at(bottom, owners, points[:, 2])
    np.maximum.at(top, owners, points[:, 2])
    bottom, top = bottom[owners], top[owners]
    full = top - bottom > 1e-3
    return np.where(full, bottom, np.nan), np.where(full, top, np.nan)


def wall_runoff_drop(vertices, faces):
    """Preserve the crest of a wall column after adding waterline sample rows."""
    _, top = wall_columns(vertices, faces)
    return np.where(np.isfinite(top), top - np.asarray(vertices)[:, 2], RUNOFF_DROP_M).astype("f4")


def retaining_wall_wash(shore, source, vertices, faces):
    """Fit film, pale deposits and bryophyte splash to the matching water level."""
    base, _ = wall_columns(vertices, faces)
    xy = vertices[:, :2]
    rise = np.full(len(xy), np.inf)
    error = np.full(len(xy), 0.065)
    inland = np.zeros(len(xy), dtype=bool)
    index, owners = shore.coast_segments
    hits, edges = index.query_nearest(shapely.points(xy), max_distance=0.42)
    bodies = owners[edges]
    for number in np.unique(bodies):
        rows = np.unique(hits[bodies == number])
        body = shore.bodies[number]
        water = body.heights(source, xy[rows])
        residual = abs(base[rows] - water)
        use = residual < error[rows]
        error[rows[use]] = residual[use]
        rise[rows[use]] = vertices[rows[use], 2] - water[use]
        inland[rows[use]] = body.water_class not in ("ocean", "swimming_pool")

    def ramp(start, end, height):
        return smoothstep(np.clip((height - start) / (end - start), 0, 1))

    # Small persistent irregularities follow the wall in world coordinates.
    patch = patch_density(source, xy, 0x7B71, scale=0.42)
    height = rise + 0.065 * (patch - 0.50)
    emerged = ramp(-0.035, 0.075, rise)
    film = 0.91 * emerged * (1 - ramp(0.10, 0.29, height))
    deposit = 0.68 * ramp(0.19, 0.32, height) * (1 - ramp(0.49, 0.72, height))
    splash = 0.82 * inland * ramp(0.08, 0.20, rise) * (1 - ramp(0.29, 0.66, height))
    return film.astype("f4"), deposit.astype("f4"), splash.astype("f4")


def shore_stone_weights(shore, source, vertices, susceptibility, *, inland_only=False):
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
        body = shore.bodies[number]
        if inland_only and body.water_class in ("ocean", "swimming_pool"):
            continue
        use = bodies == number
        rows = hits[use]
        rise = vertices[rows, 2] - body.heights(source, xy[rows])
        dry = smoothstep(np.clip((rise + 0.08) / 0.09, 0, 1))
        low = 1 - smoothstep(np.clip((rise - 0.40) / 2.6, 0, 1))
        near = 1 - smoothstep(np.clip((distance[use] - 0.75) / 7.25, 0, 1))
        np.maximum.at(weights, rows, susceptibility * dry * low * near)
    return weights


def _stone_patch(source, vertices, seed, scale, direction):
    xy = vertices[:, :2]
    altitude = vertices[:, 2] + source.datum
    phase = altitude[:, None] * (source.metres / [111319.49, 111132.0])
    return patch_density(source, xy + phase * direction, seed, scale=scale)


def _emerged_stone(source, vertices, water_bodies):
    xy = vertices[:, :2]
    exposed = np.ones(len(xy))
    if not water_bodies or not len(xy):
        return exposed
    # Preserve vertex order for height sampling. Reject distant runs of
    # masonry or rock before testing individual points against the water.
    block = 256
    starts = np.arange(0, len(xy), block)
    lower = np.minimum.reduceat(xy, starts, axis=0)
    upper = np.maximum.reduceat(xy, starts, axis=0)
    boxes = shapely.STRtree(shapely.box(*lower.T, *upper.T))
    for body in water_bodies:
        hits = boxes.query(body.footprint)
        if not len(hits):
            continue
        candidates = (starts[np.sort(hits), None] + np.arange(block)).ravel()
        candidates = candidates[candidates < len(xy)]
        rows = candidates[shapely.intersects_xy(body.footprint, *xy[candidates].T)]
        if len(rows):
            rise = vertices[rows, 2] - body.heights(source, xy[rows])
            exposed[rows] = np.minimum(
                exposed[rows], smoothstep(np.clip(rise / 0.50, 0, 1))
            )
    return exposed


def stone_cover_weights(source, vertices, faces, water_bodies, susceptibility, seed, moisture):
    """Weight exposed stone colonies by recurring moisture and surface orientation."""
    broad = _stone_patch(source, vertices, seed ^ 0x7B01, 1.3, [0.47, -0.28])
    local = _stone_patch(source, vertices, seed ^ 0xC469, 0.36, [-0.31, 0.61])
    exposed = _emerged_stone(source, vertices, water_bodies)
    normal = vertex_normals(vertices, np.asarray(faces))
    polar = normal[:, 1] * np.clip(source.lat / 15.0, -1, 1)
    equator_facing = np.maximum(0, -polar)
    exposure = 0.86 + 0.14 * polar - 0.12 * equator_facing * np.maximum(normal[:, 2], 0)
    signal = 0.67 * broad + 0.33 * local
    patch = smoothstep(np.clip((signal + 0.60 * moisture - 0.55) / 0.54, 0, 1))
    return (susceptibility * exposed * exposure * patch).astype("f4")


def stone_moss_weights(
    source, vertices, faces, water_bodies, susceptibility, seed, moisture, *,
    shelter=0.0, wet_margin=0.0, soil_contact=0.0, disturbance=1.0,
):
    """Fit a separate bryophyte cover field to the exposed faces of stable stone."""
    normal = vertex_normals(vertices, faces)
    upward = smoothstep(np.clip((normal[:, 2] + 0.13) / 0.87, 0, 1))
    polar = normal[:, 1] * np.clip(source.lat / 15.0, -1, 1)
    humidity = (
        moisture - 0.19 + 0.26 * shelter + 0.39 * wet_margin
        + 0.30 * soil_contact + 0.07 * polar
    )
    damp = smoothstep(np.clip((humidity - 0.56) / 0.38, 0, 1))
    side = 0.38 + 0.62 * np.maximum(shelter, wet_margin)
    retention = side + (1 - side) * upward
    attachment = smoothstep(np.clip((normal[:, 2] + 0.68) / 0.52, 0, 1))
    large = _stone_patch(source, vertices, seed ^ 0xAC06, 0.49, [0.47, -0.28])
    small = _stone_patch(source, vertices, seed ^ 0x4D29, 0.13, [-0.31, 0.61])
    # Persistent shade and fresh-water splash allow adjacent colonies to grow together.
    spread = 0.19 * damp * np.maximum(shelter, wet_margin)
    signal = 0.76 * large + 0.24 * small + spread
    patches = smoothstep(np.clip((signal - 0.31) / 0.39, 0, 1))
    emerged = _emerged_stone(source, vertices, water_bodies)
    return (
        susceptibility * damp * retention * attachment * disturbance * patches * emerged
    ).astype("f4")


def stone_moss_relief(source, vertices, faces, moss, distance, seed, ground_at):
    """Raise damp mats on the existing closed block surface."""
    active = (moss > 0.42) & (distance < 24.0)
    if not active.any():
        return vertices

    points = vertices[active]
    rise = points[:, 2] - ground_at(points[:, :2])
    exposed = smoothstep(np.clip((rise - 0.06) / 0.22, 0, 1))
    exposed[~np.isfinite(rise)] = 0.0
    cover = smoothstep(np.clip((moss[active] - 0.42) / 0.47, 0, 1))
    near = smoothstep(np.clip((24.0 - distance[active]) / 7.0, 0, 1))
    lobes = _stone_patch(source, points, seed ^ 0x83EA, 0.26, [0.63, 0.37])
    thickness = (0.022 + 0.039 * lobes) * cover * near * exposed
    if not thickness.any():
        return vertices

    normal = vertex_normals(vertices, faces, used=active)
    result = vertices.copy()
    result[active] += normal * thickness[:, None]
    return result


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
