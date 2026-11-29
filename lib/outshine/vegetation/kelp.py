"""Rock-attached giant kelp with buoyed fronds and a floating canopy."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.waterline_plants import LEAF_DRAFT_M, LEAF_HEIGHT_M, tube
from outshine.water.shore_grade import smoothstep
from outshine.world.mesh import Meshes

REACH_M = 32.0
MAX_SPREAD_M = 2.8
CANOPY_UNDERSIDE = "giant kelp canopy underside"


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


def kelp_meshes(source, body, bed, exclusion, eye, seed, survey):
    above, below = Meshes(), Meshes()
    for root, floor, level, rng, bottom in kelp_contacts(
        source, body, bed, exclusion, eye, seed, survey
    ):
        crown = draw_holdfast(below, root, floor, rng, bottom)
        heading = rng.uniform(0, 2 * np.pi)
        for index in range(rng.integers(3, 8)):
            azimuth = heading + 2.39996 * index + rng.uniform(-0.48, 0.48)
            displacement = rng.uniform(0.016, 0.038)
            base = crown + displacement * np.array(
                [np.cos(azimuth), np.sin(azimuth), -0.25]
            )
            draw_frond(above, below, base, level, azimuth, rng, mature=index < 3)
    return above, below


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


def draw_frond(above, below, base, level, heading, rng, *, mature):
    depth = level - base[2]
    height = depth - 0.039 if mature else depth * rng.uniform(0.48, 0.92)
    direction = np.array([np.cos(heading), np.sin(heading)])
    across = direction[::-1] * [-1, 1]
    t = np.linspace(0, 1, int(np.clip(height / 0.31, 8, 38)))
    t[1:-1] += rng.uniform(-0.22, 0.22, len(t) - 2) / (len(t) - 1)
    t = 1 - (1 - t) ** 1.32
    sway = rng.uniform(0.54, 1.32) * t**1.36 + 0.35 * np.sin(2.15 * np.pi * t)
    meander = rng.uniform(-0.68, 0.68) * np.sin(np.pi * t)
    meander += 0.085 * np.sin(3 * np.pi * t)
    xy = base[:2] + sway[:, None] * direction + meander[:, None] * across
    centres = np.column_stack((xy, base[2] + height * t))
    radius = rng.uniform(0.005, 0.012) * (1 - 0.68 * t)
    tube(below, "giant kelp stipe", centres, radius, sides=5)

    nodes = centres[1:-1:2]
    angle = (
        heading + np.arange(len(nodes)) * 2.62 + rng.uniform(-0.58, 0.58, len(nodes))
    )
    directions = np.column_stack((np.cos(angle), np.sin(angle)))
    size = rng.uniform(0.75, 1.24, len(nodes)) * (0.72 + 0.36 * t[1:-1:2])
    float_centres = nodes.copy()
    float_centres[:, :2] += 0.029 * directions
    draw_floats(below, float_centres, directions, size)
    roots = float_centres.copy()
    roots[:, :2] += 0.028 * directions
    vertices, faces = blade_ribbons(roots, directions, size, rng)
    below.add("giant kelp blade", vertices.reshape(-1, 3), faces)
    if mature:
        draw_canopy(above, below, centres[-1], heading, level, rng)


def draw_floats(mesh, centres, direction, size):
    across = direction[:, ::-1] * [-1, 1]
    rings = np.array(
        [(0, 1, 0), (0, 0, 1), (0, -1, 0), (0, 0, -1), (-1, 0, 0), (1, 0, 0)]
    )
    length, width, height = (size * extent for extent in (0.045, 0.018, 0.021))
    forward = length[:, None] * direction
    side = width[:, None] * across
    xy = forward[:, None] * rings[None, :, :1] + side[:, None] * rings[None, :, 1:2]
    z = height[:, None, None] * rings[None, :, 2:]
    vertices = centres[:, None] + np.concatenate((xy, z), axis=-1)
    edge = np.arange(4)
    successor = np.roll(edge, -1)
    faces = np.vstack(
        (
            np.column_stack((np.full(4, 4), successor, edge)),
            np.column_stack((np.full(4, 5), edge, successor)),
        )
    )
    indices = faces[None] + 6 * np.arange(len(centres))[:, None, None]
    mesh.add("giant kelp float", vertices.reshape(-1, 3), indices.reshape(-1, 3))


def blade_ribbons(roots, directions, size, rng):
    stations = 13
    t = np.linspace(0, 1, stations)[None, :, None]
    u = np.array([-1.0, 0.0, 1.0])[None, None, :]
    phase = rng.uniform(0, 2 * np.pi, len(roots))[:, None, None]
    stretch = size[:, None, None]
    undulation = np.sin(6 * np.pi * t + phase)
    envelope = np.maximum(0.012, np.sin(np.pi * (0.035 + 0.965 * t)) ** 1.24)
    width = stretch * envelope * (0.054 + 0.011 * np.sin(phase))
    curve = 0.066 * stretch * t**1.6 * np.sin(2.65 * t + phase)
    lateral = curve + width * u * (1 + 0.11 * undulation * u)
    length = (0.50 + 0.09 * np.cos(phase)) * stretch * t + np.zeros_like(u)
    across = directions[:, ::-1] * [-1, 1]
    xy = (
        length[..., None] * directions[:, None, None]
        + lateral[..., None] * across[:, None, None]
    )
    z = stretch * (
        (-0.12 + 0.058 * np.sin(phase)) * t**1.6
        + envelope * (0.022 * u * np.cos(phase + 3.8 * t) + 0.012 * u**2 * undulation)
    )
    vertices = roots[:, None, None] + np.concatenate((xy, z[..., None]), axis=-1)
    quads = 3 * np.arange(stations - 1)[:, None] + np.arange(2)
    triangles = quads[..., None, None] + np.array(((0, 3, 1), (1, 3, 4)))
    faces = (
        triangles[None]
        + (3 * stations) * np.arange(len(roots))[:, None, None, None, None]
    )
    return vertices, faces.reshape(-1, 3)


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
    vertices, faces = blade_ribbons(roots, directions, rng.uniform(0.62, 1.28, 3), rng)
    relief = 0.10 * (vertices[..., 2] - roots[:, None, None, 2])
    top = vertices.copy()
    top[..., 2] = level + LEAF_HEIGHT_M + np.abs(relief)
    above.add("giant kelp canopy", top.reshape(-1, 3), faces)
    vertices[..., 2] = level - LEAF_DRAFT_M - np.abs(relief)
    below.add(CANOPY_UNDERSIDE, vertices.reshape(-1, 3), faces[:, ::-1])
