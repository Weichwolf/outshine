"""Holdfasts, stipes, floats and blades of the brown alga Macrocystis pyrifera."""

from collections import defaultdict
from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.waterline_plants import LEAF_DRAFT_M, LEAF_HEIGHT_M, tube

from ._detail import detail_column_ribbons, detail_floats, detail_ribbons, detail_stipe

TAXON_ID = "outshine:taxon:worms:232231"
CANOPY = "giant kelp canopy"
CANOPY_UNDERSIDE = "giant kelp canopy underside"
BLADE = "giant kelp blade"
CANOPY_BLADE_REACH_M = 0.80
WATER_COLUMN_STATIONS = 13
BLADE_BATCH_SIZE = 4096
FLOAT_RINGS = np.array(
    [(0, 1, 0), (0, 0, 1), (0, -1, 0), (0, 0, -1), (-1, 0, 0), (1, 0, 0)]
)
FLOAT_FACES = np.array(
    [
        (4, 1, 0),
        (4, 2, 1),
        (4, 3, 2),
        (4, 0, 3),
        (5, 0, 1),
        (5, 1, 2),
        (5, 2, 3),
        (5, 3, 0),
    ],
    dtype=np.int32,
)

def _bake_canopy(noise, fine, grain, patches):
    mottling = np.tanh(0.68 * noise(14) + 0.45 * patches)
    tint = 0.93 + 0.17 * mottling + 0.034 * grain
    roughness = 0.33 + 0.068 * mottling + 0.013 * grain
    height = 0.00034 * grain + 0.00009 * fine
    return tint, roughness, height, 0.50 + 0.13 * patches


def _bake_blade(noise, fine, grain, patches):
    pigment = np.tanh(0.83 * noise(9.0) + 0.4 * patches)
    tint = 0.96 + 0.18 * pigment + 0.023 * grain
    height = 0.00031 * grain + 0.00009 * fine
    return tint, 0.61 + 0.044 * pigment, height, 0.50 + 0.12 * patches


MATERIALS = {
    "giant kelp holdfast": PlantMaterial((0.096, 0.061, 0.026), 0.82),
    "giant kelp stipe": PlantMaterial((0.197, 0.112, 0.036), 0.72),
    "giant kelp float": PlantMaterial((0.244, 0.158, 0.042), 0.54),
    BLADE: PlantMaterial(
        (0.224, 0.152, 0.041), 0.61, transmission=0.37,
        detail=BLADE, detail_scale=(0.81, 7.31, 0.0024),
        bake_detail=_bake_blade, detail_seed=18331,
    ),
    CANOPY: PlantMaterial(
        (0.125, 0.080, 0.027), 0.33,
        detail=CANOPY, detail_scale=(1.11, 9.43, 0.003),
        bake_detail=_bake_canopy, detail_seed=18329,
    ),
    CANOPY_UNDERSIDE: PlantMaterial((0.217, 0.135, 0.037), 0.61, transmission=0.33),
}


class KelpMeshes:
    def __init__(self):
        self.parts = defaultdict(list)

    def add(self, name, vertices, faces):
        self.parts[name].append(
            (np.asarray(vertices), np.asarray(faces, dtype=np.int32))
        )

    def assemble(self):
        meshes = {}
        for name, parts in self.parts.items():
            vertices, faces = zip(*parts, strict=True)
            offsets = np.cumsum([0, *(len(part) for part in vertices[:-1])])
            meshes[name] = (
                np.concatenate(vertices),
                np.concatenate(
                    [part + offset for part, offset in zip(faces, offsets, strict=True)]
                ),
            )
        return meshes


class WaterColumn:
    def __init__(self):
        self.stipes = defaultdict(list)
        self.leaves = []

    def emit(self, mesh, detail):
        for paths in self.stipes.values():
            centres, radii, time = map(np.stack, zip(*paths, strict=True))
            centres, keep = detail_stipe(centres, radii, time, detail)
            fronds, _ = np.nonzero(keep)
            tube(
                mesh,
                "giant kelp stipe",
                centres[keep],
                radii[keep],
                sides=5,
                links=fronds[1:] == fronds[:-1],
            )

        if not self.leaves:
            return
        leaves = tuple(map(np.concatenate, zip(*self.leaves, strict=True)))
        for start in range(0, len(leaves[0]), BLADE_BATCH_SIZE):
            stop = start + BLADE_BATCH_SIZE
            centres, directions, size, phase = (values[start:stop] for values in leaves)
            keep, float_size = detail_floats(centres, size, detail)
            if keep.any():
                draw_floats(mesh, centres[keep], directions[keep], float_size)
            roots = centres.copy()
            roots[:, :2] += 0.028 * directions
            vertices = submerged_ribbons(roots, directions, size, phase)
            for patch in detail_column_ribbons(vertices, detail):
                if len(patch):
                    mesh.add(BLADE, patch.reshape(-1, 3), blade_faces(patch))


def draw_holdfast(mesh, xy, floor, rng, bottom):
    crown = np.array([*xy, floor + rng.uniform(0.075, 0.15)])
    count = rng.integers(15, 25)
    phase = rng.uniform(0, 2 * np.pi) + np.arange(count) * 2.39996
    phase += rng.uniform(-0.52, 0.52, count)
    t = np.linspace(0, 1, 6)[None, :]
    outer = rng.uniform(0.11, 0.35, (count, 1))
    inner = rng.uniform(0.017, 0.055, (count, 1))
    radius = inner + (outer - inner) * (1 - t) ** 1.22
    twist = rng.uniform(-1.56, 1.56, (count, 1))
    angle = phase[:, None] + twist * t + 0.29 * np.sin(np.pi * t + phase[:, None])
    lateral = xy + radius[..., None] * np.stack((np.cos(angle), np.sin(angle)), axis=-1)
    terrain = bottom(lateral.reshape(-1, 2)).reshape(count, -1)
    for path, elevations in zip(lateral, terrain, strict=True):
        if np.isfinite(elevations).all():
            lift = rng.uniform(0.012, 0.040) * np.sin(np.pi * t[0]) - 0.006
            height = elevations + lift
            height += (crown[2] + rng.uniform(-0.022, 0.015) - height[-1]) * t[0] ** 3
            tube(
                mesh,
                "giant kelp holdfast",
                np.column_stack((path, height)),
                rng.uniform(0.7, 1.3)
                * np.array([0.003, 0.006, 0.008, 0.010, 0.011, 0.012]),
                sides=5,
            )
    collar = np.broadcast_to(crown, (6, 3)).copy()
    collar[:, 2] = np.linspace(floor - 0.006, crown[2] + 0.005, len(collar))
    tube(
        mesh,
        "giant kelp holdfast",
        collar,
        np.array([0.045, 0.062, 0.064, 0.056, 0.051, 0.044]),
        sides=5,
    )
    return crown


@cache
def unit_stations(count):
    return np.linspace(0, 1, count)


def draw_frond(below, base, level, heading, rng, *, mature, water_column):
    depth = level - base[2]
    height = depth - 0.039 if mature else depth * rng.uniform(0.48, 0.92)
    direction = np.array([np.cos(heading), np.sin(heading)])
    across = direction[::-1] * [-1, 1]
    t = unit_stations(int(np.clip(height / 0.31, 8, 38))).copy()
    t[1:-1] += rng.uniform(-0.22, 0.22, len(t) - 2) / (len(t) - 1)
    t = 1 - (1 - t) ** 1.32
    sway = rng.uniform(0.54, 1.32) * t**1.36 + 0.35 * np.sin(2.15 * np.pi * t)
    meander = rng.uniform(-0.68, 0.68) * np.sin(np.pi * t)
    meander += 0.085 * np.sin(3 * np.pi * t)
    xy = base[:2] + sway[:, None] * direction + meander[:, None] * across
    centres = np.column_stack((xy, base[2] + height * t))
    radius = rng.uniform(0.005, 0.012) * (1 - 0.68 * t)
    nodes = centres[1:-1:2]
    angle = (
        heading + np.arange(len(nodes)) * 2.62 + rng.uniform(-0.58, 0.58, len(nodes))
    )
    directions = np.column_stack((np.cos(angle), np.sin(angle)))
    size = rng.uniform(0.75, 1.24, len(nodes)) * (0.72 + 0.36 * t[1:-1:2])
    float_centres = nodes.copy()
    float_centres[:, :2] += 0.029 * directions
    phase = rng.uniform(0, 2 * np.pi, len(nodes))
    if water_column is None:
        tube(below, "giant kelp stipe", centres, radius, sides=5)
        draw_floats(below, float_centres, directions, size)
        roots = float_centres.copy()
        roots[:, :2] += 0.028 * directions
        vertices = submerged_ribbons(roots, directions, size, phase)
        below.add(BLADE, vertices.reshape(-1, 3), blade_faces(vertices))
    else:
        water_column.stipes[len(centres)].append((centres, radius, t))
        water_column.leaves.append((float_centres, directions, size, phase))
    return centres[-1]


def draw_floats(mesh, centres, direction, size):
    across = direction[:, ::-1] * [-1, 1]
    length, width, height = (size * extent for extent in (0.045, 0.018, 0.021))
    forward = length[:, None] * direction
    side = width[:, None] * across
    xy = (
        forward[:, None] * FLOAT_RINGS[None, :, :1]
        + side[:, None] * FLOAT_RINGS[None, :, 1:2]
    )
    z = height[:, None, None] * FLOAT_RINGS[None, :, 2:]
    vertices = centres[:, None] + np.concatenate((xy, z), axis=-1)
    indices = (
        FLOAT_FACES[None] + 6 * np.arange(len(centres), dtype=np.int32)[:, None, None]
    )
    mesh.add("giant kelp float", vertices.reshape(-1, 3), indices.reshape(-1, 3))


@cache
def blade_profile(stations):
    t = unit_stations(stations)[None, :, None]
    u = np.array([-1.0, 0.0, 1.0])[None, None, :]
    envelope = np.maximum(0.012, np.sin(np.pi * (0.035 + 0.965 * t)) ** 1.24)
    return t, u, t**1.6, envelope


def blade_ribbons(roots, directions, size, phase, stations=13):
    t, u, curvature, envelope = blade_profile(stations)
    phase = phase[:, None, None]
    stretch = size[:, None, None]
    undulation = np.sin(6 * np.pi * t + phase)
    width = stretch * envelope * (0.054 + 0.011 * np.sin(phase))
    curve = 0.066 * stretch * curvature * np.sin(2.65 * t + phase)
    lateral = curve + width * u * (1 + 0.11 * undulation * u)
    length = (0.50 + 0.09 * np.cos(phase)) * stretch * t + np.zeros_like(u)
    across = directions[:, ::-1] * [-1, 1]
    xy = (
        length[..., None] * directions[:, None, None]
        + lateral[..., None] * across[:, None, None]
    )
    z = stretch * (
        (-0.12 + 0.058 * np.sin(phase)) * curvature
        + envelope * (0.022 * u * np.cos(phase + 3.8 * t) + 0.012 * u**2 * undulation)
    )
    return roots[:, None, None] + np.concatenate((xy, z[..., None]), axis=-1)


def submerged_ribbons(roots, directions, size, phase):
    t, u, _, _ = blade_profile(WATER_COLUMN_STATIONS)
    phase = phase[:, None, None]
    stretch = size[:, None, None]
    envelope = np.maximum(0.008, np.sin(np.pi * (0.014 + 0.986 * t)) ** 0.92)
    margin = np.sin(5.5 * np.pi * t + phase + 1.3 * u)
    width = envelope * (0.057 + 0.015 * np.sin(phase)) * u * (1 + 0.10 * margin)
    roll = (0.32 + 0.59 * t) * np.sin(phase + 4.1 * t)
    spine = 0.097 * t**1.35 * np.sin(phase + 3.2 * t)
    droop = -(0.075 + 0.049 * np.cos(phase)) * t - 0.056 * t**3
    droop += 0.030 * np.sin(np.pi * t) * np.sin(phase + 5.0 * t)
    lateral = stretch * (spine + width * np.cos(roll))
    forward = stretch * ((0.52 + 0.09 * np.cos(phase)) * t) + np.zeros_like(u)
    across = directions[:, ::-1] * [-1, 1]
    xy = (
        forward[..., None] * directions[:, None, None]
        + lateral[..., None] * across[:, None, None]
    )
    z = stretch * (droop + width * np.sin(roll) + 0.012 * envelope * u**2 * margin)
    return roots[:, None, None] + np.concatenate((xy, z[..., None]), axis=-1)


def canopy_ribbons(roots, directions, size, phase):
    stations = 13
    vertices = blade_ribbons(roots, directions, size, phase, stations)
    t, u, _, envelope = blade_profile(stations)
    phase = phase[:, None, None]
    stretch = size[:, None, None]
    across = directions[:, ::-1] * [-1, 1]
    ripple = np.sin(5 * np.pi * t + phase + 1.1 * u)
    inset = 0.005 * stretch * envelope * ripple * u
    vertices[..., :2] += inset[..., None] * across[:, None, None]
    body = np.sin(np.pi * t) ** 0.85
    camber = 0.010 * np.sin(2 * np.pi * t + phase)
    twist = 0.026 * u * np.sin(3.8 * t + phase)
    margin = 0.013 * u**2 * ripple
    vertices[..., 2] = roots[:, None, None, 2] + stretch * body * (
        camber + twist + margin
    )
    return vertices


@cache
def blade_indices(stations):
    quads = 3 * np.arange(stations - 1, dtype=np.int32)[:, None] + np.arange(
        2, dtype=np.int32
    )
    return (
        quads[..., None, None] + np.array(((0, 3, 1), (1, 3, 4)), dtype=np.int32)
    ).reshape(-1, 3)


def blade_faces(vertices):
    blades, stations = vertices.shape[:2]
    offsets = (3 * stations) * np.arange(blades, dtype=np.int32)
    faces = blade_indices(stations)[None] + offsets[:, None, None]
    return faces.reshape(-1, 3)


def draw_canopy(above, below, tip, heading, level, rng, detail):
    angles = heading + rng.uniform(-1.10, 1.10, 3)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    roots = np.broadcast_to([*tip[:2], level], (3, 3))
    tube(
        below,
        "giant kelp stipe",
        np.array([tip, [*tip[:2], level]]),
        np.full(2, 0.004),
        sides=5,
    )
    size = rng.uniform(0.62, 1.28, 3)
    add_canopy_blades(
        above, below, level, roots, directions, size, rng.uniform(0, 2 * np.pi, 3), detail
    )


def draw_surface_frond(above, below, tip, level, heading, length, rng, detail):
    segments = max(2, int(np.ceil(length / 0.24)))
    phase = unit_stations(segments)
    turns = heading + rng.uniform(-0.68, 0.68) * phase
    turns += 0.22 * np.sin(2 * np.pi * phase + rng.uniform(0, 2 * np.pi))
    steps = (length / segments) * np.column_stack((np.cos(turns), np.sin(turns)))
    xy = tip[:2] + np.vstack((np.zeros(2), np.cumsum(steps, axis=0)))
    z = np.full(len(xy), level - 0.021)
    z[0] = tip[2]
    tangents = np.gradient(xy, axis=0)
    tangents /= np.linalg.norm(tangents, axis=1, keepdims=True)
    lateral = np.column_stack((-tangents[:, 1], tangents[:, 0], np.zeros(len(xy))))
    tube(
        below,
        "giant kelp stipe",
        np.column_stack((xy, z)),
        np.linspace(0.0044, 0.0025, len(xy)),
        sides=5,
        lateral=lateral,
    )

    side = rng.choice((-1, 1)) * (-1) ** np.arange(segments)
    angles = turns + side * rng.uniform(0.65, 1.15, segments)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    size = rng.uniform(0.71, 1.14, segments) * (1 - 0.42 * phase**2)
    floats = np.column_stack((xy[1:] + directions * 0.030, z[1:] - 0.006))
    draw_floats(below, floats, directions, size)
    roots = np.column_stack(
        (floats[:, :2] + directions * 0.028, np.full(segments, level))
    )
    add_canopy_blades(
        above, below, level, roots, directions, size,
        rng.uniform(0, 2 * np.pi, segments), detail,
    )


def add_canopy_blades(above, below, level, roots, directions, size, phase, detail):
    vertices = canopy_ribbons(roots, directions, size, phase)
    relief = vertices[..., 2] - level
    extent = np.hypot(relief, 0.002)
    # Morph the finished draws together so both converge on their own coarse edges.
    surfaces = np.stack((
        vertices[..., 0],
        vertices[..., 1],
        level + LEAF_HEIGHT_M + 0.5 * (relief + extent),
        level - LEAF_DRAFT_M + 0.5 * (relief - extent),
    ), axis=-1)
    patches = (
        (surfaces,) if detail is None
        else detail_ribbons(surfaces, roots, detail, pixel_range=(0.55, 1.4))
    )
    for patch in patches:
        if not len(patch):
            continue
        faces = blade_faces(patch)
        above.add(CANOPY, patch[..., :3].reshape(-1, 3), faces)
        below.add(
            CANOPY_UNDERSIDE, patch[..., [0, 1, 3]].reshape(-1, 3), faces[:, ::-1]
        )
