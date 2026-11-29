"""Rock-attached giant kelp with buoyed fronds and a floating canopy."""

from collections import defaultdict
from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.kelp_detail import detail_floats, detail_ribbons, detail_stipe
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.waterline_plants import LEAF_DRAFT_M, LEAF_HEIGHT_M, tube
from outshine.water.shore_grade import smoothstep

REACH_M = 32.0
MAX_SPREAD_M = 2.8
CANOPY_UNDERSIDE = "giant kelp canopy underside"
CANOPY_BLADE_REACH_M = 0.80
WATER_COLUMN_STATIONS = 7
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
            vertices = blade_ribbons(
                roots, directions, size, phase, WATER_COLUMN_STATIONS
            )
            for patch in detail_ribbons(vertices, roots, detail):
                if len(patch):
                    mesh.add(
                        "giant kelp blade", patch.reshape(-1, 3), blade_faces(patch)
                    )


def kelp_contacts(source, body, bed, exclusion, eye, seed, survey):
    recipe = survey.recipe["kelp"]
    shallow, deep = map(float, recipe["depth_m"])
    density = float(recipe["holdfasts_per_m2"])
    if not (0 < shallow < deep < np.inf and 0 < density < np.inf):
        raise ValueError(
            "kelp requires ordered finite depths and positive finite density"
        )
    habitat = body.footprint.difference(exclusion).buffer(-MAX_SPREAD_M)
    sites = tuple(tile_sites(source, eye, REACH_M, seed, density=density, cell_size=4))
    if habitat.is_empty or not sites or not len(bed[1]):
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    eligible = shapely.contains_xy(habitat, *xy.T) & survey.kelp_eligible(xy)
    xy, marks = xy[eligible], marks[eligible]
    if not len(xy):
        return
    bottom = indexed_surface_elevations(bed)
    floors = bottom(xy)
    levels = body.heights(source, xy)
    depths = levels - floors
    depth_band = (depths > shallow) & (depths < deep)
    xy, marks, floors, levels, depths = (
        values[depth_band] for values in (xy, marks, floors, levels, depths)
    )
    rock = survey.substrate.sample(source, xy, attachment=True)
    patch = patch_density(source, xy, seed ^ 0xB1D2, scale=0.70)
    margin = np.minimum(depths - shallow, deep - depths)
    cover = rock * (0.48 + 0.52 * patch) * smoothstep(np.clip(margin / 1.1, 0, 1))
    keep = marks[:, 2] < cover
    for root, floor, level, mark in zip(
        xy[keep], floors[keep], levels[keep], marks[keep], strict=True
    ):
        yield (
            root,
            floor,
            level,
            np.random.default_rng(seed ^ int(mark[1] * 2**32)),
            bottom,
        )


def kelp_meshes(source, body, bed, exclusion, eye, seed, survey, *, detail=None):
    above, below = KelpMeshes(), KelpMeshes()
    growth = survey.recipe["kelp"].get("growth")
    boundary = None
    if growth is not None:
        few, typical, many = growth["surface_fronds"]
        shortest, longest = growth["longest_surface_frond_m"]
        if not (
            all(type(value) is int for value in (few, typical, many))
            and 1 <= few <= typical <= many
            and few < many <= 64
            and 0 < shortest < longest <= REACH_M / 2
        ):
            raise ValueError("kelp growth requires bounded frond counts and lengths")
        boundary = body.footprint.difference(exclusion).boundary
    else:
        detail = None
    water_column = None if detail is None else WaterColumn()

    for root, floor, level, rng, bottom in kelp_contacts(
        source, body, bed, exclusion, eye, seed, survey
    ):
        crown = draw_holdfast(below, root, floor, rng, bottom)
        heading = rng.uniform(0, 2 * np.pi)
        if boundary is None:
            mature = 3
            count = rng.integers(3, 8)
        else:
            mature = round(rng.triangular(few, typical, many))
            count = mature + rng.integers(2, 7)
            longest_length = rng.uniform(shortest, longest)
            clearance = boundary.distance(shapely.Point(root))
        for index in range(count):
            azimuth = heading + 2.39996 * index + rng.uniform(-0.48, 0.48)
            displacement = rng.uniform(0.016, 0.038)
            base = crown + displacement * np.array(
                [np.cos(azimuth), np.sin(azimuth), -0.25]
            )
            tip = draw_frond(
                below,
                base,
                level,
                azimuth,
                rng,
                mature=index < mature,
                blade_stations=13 if boundary is None else WATER_COLUMN_STATIONS,
                water_column=water_column,
            )
            if index >= mature:
                continue
            if boundary is None:
                draw_canopy(above, below, tip, azimuth, level, rng)
                continue
            fraction = 1 if index == 0 else rng.uniform(0.10, 0.88)
            span = clearance - np.linalg.norm(tip[:2] - root) - CANOPY_BLADE_REACH_M
            length = min(longest_length * fraction, span)
            direction = heading + rng.uniform(-0.92, 0.92)
            if length >= 0.25:
                draw_surface_frond(above, below, tip, level, direction, length, rng)
            else:
                draw_canopy(above, below, tip, direction, level, rng)
    if water_column is not None:
        water_column.emit(below, detail)
    return above.assemble(), below.assemble()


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


def draw_frond(
    below, base, level, heading, rng, *, mature, blade_stations, water_column
):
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
        vertices = blade_ribbons(roots, directions, size, phase, blade_stations)
        below.add("giant kelp blade", vertices.reshape(-1, 3), blade_faces(vertices))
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


def draw_canopy(above, below, tip, heading, level, rng):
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
    vertices = blade_ribbons(roots, directions, size, rng.uniform(0, 2 * np.pi, 3))
    add_canopy_blades(above, below, vertices, level)


def draw_surface_frond(above, below, tip, level, heading, length, rng):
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
    vertices = blade_ribbons(
        roots, directions, size, rng.uniform(0, 2 * np.pi, segments), stations=7
    )
    add_canopy_blades(above, below, vertices, level)


def add_canopy_blades(above, below, vertices, level):
    faces = blade_faces(vertices)
    relief = 0.10 * (vertices[..., 2] - level)
    top = vertices.copy()
    top[..., 2] = level + LEAF_HEIGHT_M + np.abs(relief)
    above.add("giant kelp canopy", top.reshape(-1, 3), faces)
    vertices[..., 2] = level - LEAF_DRAFT_M - np.abs(relief)
    below.add(CANOPY_UNDERSIDE, vertices.reshape(-1, 3), faces[:, ::-1])
