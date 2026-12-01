"""Fluted boles and deciduous crowns of Taxodium distichum."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.tube_topology import close_rings
from outshine.vegetation.woody_axis import woody_axis

TAXON_ID = "outshine:taxon:wcvp:378596"
PROFILE = "bald-cypress-1"
POND_CYPRESS_TAXON_ID = "outshine:taxon:wcvp:385841"
DWARF_PROFILE = "dwarf-pond-cypress-1"
BARK = "bald cypress bark"
FOLIAGE = "bald cypress foliage"
HEIGHTS = (10.5, 14.2, 18.5, 23.4)
STEM_RADII = (0.24, 0.34, 0.46, 0.59)
# Reserve the upper reach of both detail levels and seasons before fitting roots.
CROWN_RESERVATION_M = (3.70, 5.00, 6.86, 8.96)
DWARF_HEIGHTS = (1.65, 2.33, 2.89, 3.53)
DWARF_STEM_RADII = (0.024, 0.029, 0.038, 0.044)
DWARF_RESERVATION_M = (1.08, 1.22, 1.85, 2.23)

MATERIALS = {
    BARK: PlantMaterial(
        (0.157, 0.142, 0.128), 0.92,
        detail="eucalypt fibrous bark",
        relief=0.38,
    ),
    FOLIAGE: PlantMaterial((0.118, 0.202, 0.056), 0.72, transmission=0.19, detail="leaf"),
}


def foliage_in_season(month):
    return 3 <= month <= 11


def fluted_bole(variant, detailed, rng, *, dwarf=False):
    height, diameter_radius = HEIGHTS[variant], STEM_RADII[variant]
    if dwarf:
        height, diameter_radius = DWARF_HEIGHTS[variant], DWARF_STEM_RADII[variant]
    foot = diameter_radius * 5.2
    rings = 44 if detailed else 21
    sides = 48 if detailed else 20
    t = np.unique(np.r_[np.linspace(0, 1, rings), [0.007, 0.018, 0.033, 0.061, 0.091]])
    z = height * t - (0.045 if dwarf else 0.17)
    bend = rng.uniform(-0.065, 0.065, 2) * height
    wave = rng.uniform(-0.031, 0.031, 2) * height
    xy = t[:, None] ** 1.6 * bend + np.sin(2 * np.pi * t[:, None]) * wave
    if dwarf:
        xy *= 2.1
        xy += np.sin(11 * t[:, None]) * t[:, None] * (1.8 * wave)
    axis = np.column_stack((xy, z))
    theta = np.arange(sides) * (2 * np.pi / sides)
    count = 7 + variant % 3
    angles = np.arange(count) * (2 * np.pi / count)
    angles += rng.uniform(-0.20, 0.20, count)
    reach = diameter_radius * rng.uniform(0.57, 2.53, count)
    shoulders = foot * rng.uniform(0.47, 1.57, count)
    twist = rng.uniform(-0.25, 0.25, count) * np.minimum(t[:, None] * 4, 1)
    phase = theta[None, :, None] - angles - twist[:, None, :]
    width = rng.uniform(7, 16, count) if dwarf else rng.uniform(19, 37, count)
    if not detailed:
        width = np.minimum(width, 18)
    lobes = np.exp((np.cos(phase) - 1) * width)
    decay = np.exp(-2.1 * (np.maximum(z + 0.05, 0)[:, None] / shoulders) ** 1.30)
    buttresses = (lobes * (decay * reach)[:, None, :]).sum(axis=2)
    tip_radius = 0.0024 if dwarf else 0.009
    bole = (tip_radius + diameter_radius * (1 - t) ** 1.12)[:, None]
    bole = bole * (1 + 0.09 * np.cos(3 * theta - 12 * t[:, None]))
    swell = 0.30 * diameter_radius * np.exp(-np.maximum(z, 0) / (foot * 0.41))
    radius = bole + buttresses + swell[:, None]
    radial = np.column_stack((np.cos(theta), -np.sin(theta), np.zeros(sides)))
    surface = axis[:, None] + radius[..., None] * radial
    around = np.roll(surface, -1, axis=1) - np.roll(surface, 1, axis=1)
    along = np.gradient(surface, t, axis=0)
    normals = np.cross(along, around)
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    tangents = np.broadcast_to((0.0, 0.0, 1.0), axis.shape)
    mesh = close_rings(surface, normals, axis, tangents)
    return mesh, t, axis


def crown_limbs(meshes, t, axis, variant, detailed, rng):
    height = HEIGHTS[variant]
    direction = rng.uniform(0, 2 * np.pi)
    shoots = []
    count = (13, 15, 18, 20)[variant]
    lower = (0.37, 0.48, 0.41, 0.38)[variant]
    locations = np.linspace(lower, 0.95, count) + rng.uniform(-0.034, 0.034, count)
    for index, station in enumerate(locations):
        origin = np.array([np.interp(station, t, component) for component in axis.T])
        heading = direction + 2.39996 * index + rng.uniform(-0.97, 0.97)
        length = height * (0.29 - 0.15 * station) * rng.uniform(0.52, 1.38)
        lift = length * rng.uniform(-0.12, 0.82)
        thickness = (0.098 - 0.061 * station) * height / 14 * rng.uniform(0.69, 1.36)
        if (variant, index) in ((1, 6), (3, 2)):
            lift += height * (0.52 - 0.24 * station)
            thickness *= 1.67
        delta = np.array([length * np.cos(heading), length * np.sin(heading), lift])
        curve = woody_axis(
            meshes,
            (
                origin,
                origin + delta * 0.30,
                origin + delta * 0.63 - [0, 0, 0.22 * lift],
                origin + delta,
            ),
            thickness,
            0.0025,
            rng,
            stations=10 if detailed else 6,
            sides=8 if detailed else 5,
            wander=0.043 * length,
            material=BARK,
        )
        branchlets(meshes, curve, length, heading, detailed, shoots, rng)
    return shoots


def branchlets(meshes, limb, length, heading, detailed, shoots, rng):
    for index, t in enumerate(np.linspace(0.23, 0.99, 7)):
        base = limb(t)
        angle = heading + (-1) ** index * rng.uniform(0.49, 1.48)
        spread = length * (0.36 - 0.18 * t) * rng.uniform(0.68, 1.48)
        offset = spread * np.array(
            [np.cos(angle), np.sin(angle), rng.uniform(0.06, 0.68)]
        )
        twig = woody_axis(
            meshes,
            (base, base + 0.36 * offset - [0, 0, 0.15 * spread], base + offset),
            0.009 * (1 - 0.59 * t) * np.sqrt(length),
            0.0011,
            rng,
            stations=6 if detailed else 4,
            sides=5 if detailed else 3,
            wander=0.027 * spread,
            material=BARK,
        )
        for ordinal, u in enumerate(np.linspace(0.37, 1.0, 5)):
            start = twig(u)
            bearing = angle + (-1) ** ordinal * rng.uniform(0.35, 1.32)
            span = (0.24 + 0.22 * spread) * rng.uniform(0.64, 1.46)
            vector = span * np.array(
                [np.cos(bearing), np.sin(bearing), rng.uniform(-0.33, 0.61)]
            )
            shoots.append((start, vector))


def dwarf_limbs(meshes, t, axis, variant, detailed, rng):
    height = DWARF_HEIGHTS[variant]
    direction = rng.uniform(0, 2 * np.pi)
    stations = np.linspace((0.31, 0.45, 0.39, 0.52)[variant], 0.96, 7 + variant)
    shoots = []
    for index, station in enumerate(
        stations + rng.uniform(-0.052, 0.029, len(stations))
    ):
        origin = np.array([np.interp(station, t, component) for component in axis.T])
        heading = direction + 2.39996 * index + rng.uniform(-0.9, 0.9)
        reach = height * (0.51 - 0.29 * station) * rng.uniform(0.55, 1.38)
        if index == 1 and variant % 2:
            heading = direction + 0.55
            reach *= 1.23
        outward = reach * np.array((np.cos(heading), np.sin(heading), 0))
        sideways = reach * np.array((-np.sin(heading), np.cos(heading), 0))
        rise = rng.uniform(0.20, 0.62) * reach
        curve = woody_axis(
            meshes,
            (
                origin,
                origin + 0.24 * outward - 0.18 * sideways + [0, 0, 0.12 * reach],
                origin + 0.68 * outward + 0.20 * sideways + [0, 0, 0.14 * rise],
                origin + outward + [0, 0, rise],
            ),
            (0.016 - 0.009 * station) * height / 2,
            0.0012,
            rng,
            stations=10 if detailed else 6,
            sides=8 if detailed else 5,
            wander=0.045 * reach,
            material=BARK,
        )
        branchlets(meshes, curve, reach, heading, detailed, shoots, rng)
    return [
        (start, vector * (0.55, 0.55, 0.2) + (0, 0, 0.105)) for start, vector in shoots
    ]


def pond_cypress_leaves(meshes, shoots, detailed):
    starts, shoots = np.asarray(shoots).transpose(1, 0, 2)
    length = np.linalg.norm(shoots, axis=1)
    axis = shoots / length[:, None]
    side = np.column_stack((-axis[:, 1], axis[:, 0], np.zeros(len(axis))))
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    normal = np.cross(axis, side)
    taper = np.array((0.07, 0.65, 0.34, 1.0, 0.42, 0.76, 0.32, 0.55, 0.03))
    stations = np.linspace(0.035, 1, len(taper))
    centres = starts[:, None] + stations[None, :, None] * shoots[:, None]
    breadth = np.clip(0.16 * length, 0.011, 0.024)
    radius = breadth[:, None] * taper
    spans = 2 * np.arange(len(taper) - 1)
    quads = np.array(((0, 1, 2), (1, 3, 2)))
    faces = (quads[None] + spans[:, None, None]).reshape(-1, 3)
    faces = faces[None] + (2 * len(taper) * np.arange(len(starts)))[:, None, None]
    for cross in (side, normal):
        edge = radius[..., None] * cross[:, None]
        panels = np.stack((centres - edge, centres + edge), axis=2)
        meshes.add(FOLIAGE, panels.reshape(-1, 3), faces.reshape(-1, 3))
    if not detailed:
        return
    count = 18
    t = np.linspace(0.07, 0.95, count)
    roll = np.arange(count) * 2.39996
    radial = np.cos(roll)[None, :, None] * side[:, None]
    radial += np.sin(roll)[None, :, None] * normal[:, None]
    base = starts[:, None] + t[None, :, None] * shoots[:, None]
    taper = 0.35 + 0.65 * np.sin(np.pi * t)
    lift = 0.0036 * taper
    span = 0.012 * taper
    tip = base + span[None, :, None] * axis[:, None] + lift[None, :, None] * radial
    middle = base + 0.46 * (tip - base)
    width = 0.0016 * np.cross(axis[:, None], radial)
    panels = np.stack((base, middle - width, middle + width, tip), axis=2)
    faces = 4 * np.arange(len(base) * count, dtype=np.int32)[:, None, None]
    faces = faces + np.array(((0, 1, 2), (1, 3, 2)))
    meshes.add(FOLIAGE, panels.reshape(-1, 3), faces.reshape(-1, 3))


def feather_sprays(meshes, shoots, detailed):
    starts, directions = np.asarray(shoots).transpose(1, 0, 2)
    stipe = np.linspace(0, 1, 19 if detailed else 8)
    length = np.linalg.norm(directions, axis=1)
    side = np.column_stack((-directions[:, 1], directions[:, 0], np.zeros(len(starts))))
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    station = starts[:, None, :] + stipe[None, :, None] * directions[:, None, :]
    station[..., 2] -= length[:, None] * 0.13 * stipe[None, :] ** 2

    thickness = np.linspace(0.0023, 0.00035, len(stipe))
    edge = (
        station[:, :, None, :]
        + side[:, None, None, :]
        * thickness[None, :, None, None]
        * np.array([-1, 1])[None, None, :, None]
    )
    starts_at = 2 * np.arange(len(stipe) - 1)
    strip = (
        np.stack(
            (
                (starts_at, starts_at + 1, starts_at + 2),
                (starts_at + 1, starts_at + 3, starts_at + 2),
            ),
            axis=1,
        )
        .reshape(3, -1)
        .T
    )
    faces = strip[None] + (2 * len(stipe) * np.arange(len(edge)))[:, None, None]
    meshes.add(BARK, edge.reshape(-1, 3), faces.reshape(-1, 3))
    return station, side, directions


def needle_rows(meshes, station, side, directions):
    bases = station[:, 1:, None, :]
    length = np.linalg.norm(directions, axis=1)
    along = directions / length[:, None]
    stations = np.linspace(0.08, 0.96, bases.shape[1])
    leaf_length = (0.012 + 0.025 * length[:, None]) * (
        0.52 + 0.55 * np.sin(np.pi * stations)
    )
    tips = (
        bases
        + (
            side[:, None, None, :]
            * leaf_length[:, :, None, None]
            * np.array([-1, 1])[None, None, :, None]
        )
        + (0.58 * leaf_length)[:, :, None, None] * along[:, None, None, :]
    )
    bases = np.broadcast_to(bases, tips.shape)
    middle = bases + (tips - bases) * 0.45
    breadth = 0.00125 * along[:, None, None, :]
    panels = np.stack(
        (bases, middle - breadth, middle + breadth, tips), axis=-2
    ).reshape(-1, 4, 3)
    indices = np.arange(len(panels), dtype=np.int32)[:, None, None] * 4
    faces = indices + np.array(((0, 1, 2), (1, 3, 2)))
    meshes.add(FOLIAGE, panels.reshape(-1, 3), faces.reshape(-1, 3))


def grouped_feathers(meshes, shoots, rng):
    starts, direction = np.asarray(shoots).transpose(1, 0, 2)
    count = len(starts)
    length = np.linalg.norm(direction, axis=1)
    axis = direction / length[:, None]
    side = np.column_stack((-axis[:, 1], axis[:, 0], np.zeros(count)))
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    normal = np.cross(axis, side)
    stations = np.array([0.0, 0.19, 0.43, 0.61, 0.78, 1.0])
    lateral = np.array([0.04, 0.86, 1.0, 0.61, 0.48, 0.02])
    index = 2 * np.arange(len(stations) - 1)
    strip_faces = np.array(
        ((index, index + 1, index + 2), (index + 1, index + 3, index + 2))
    )
    strip_faces = strip_faces.transpose(0, 2, 1).reshape(-1, 3)
    for index, attachment in enumerate((0.21, 0.43, 0.63, 0.81)):
        lean = rng.uniform(0.43, 1.28, count)
        drape = rng.uniform(0.08, 0.32, count)
        bearing = (1 if index % 2 else -1) * np.cos(lean)[:, None] * side
        reach = (0.13 + 0.30 * length) * rng.uniform(0.71, 1.38, count)
        arrow = bearing + np.sin(lean)[:, None] * axis
        arrow[:, 2] -= drape
        cross = np.cross(arrow, normal)
        cross /= np.linalg.norm(cross, axis=1, keepdims=True)
        pitch = rng.uniform(-0.96, 0.96, count)
        cross = np.cos(pitch)[:, None] * cross + np.sin(pitch)[:, None] * normal
        root = starts + attachment * direction
        centres = (
            root[:, None, :]
            + (reach[:, None] * stations)[:, :, None] * arrow[:, None, :]
        )
        centres[..., 2] -= (0.20 * reach[:, None]) * stations**1.6
        width = (0.05 + 0.12 * length) * rng.uniform(0.69, 1.34, count)
        edge = (
            width[:, None, None]
            * lateral[None, :, None]
            * rng.uniform(0.58, 1.20, (count, len(stations), 2))
        )
        edge[..., 0] *= -1
        vertices = centres[:, :, None, :] + edge[..., None] * cross[:, None, None, :]
        faces = (
            strip_faces[None] + (2 * len(stations) * np.arange(count))[:, None, None]
        )
        meshes.add(FOLIAGE, vertices.reshape(-1, 3), faces.reshape(-1, 3))


@cache
def bald_cypress(variant, detailed, *, leaf_on):
    seed = 0xAD12 + 163 * variant
    meshes = MeshBuffers()
    bole, t, axis = fluted_bole(variant, detailed, np.random.default_rng(seed))
    meshes.add(BARK, bole["vertices"], bole["faces"])
    shoots = crown_limbs(
        meshes, t, axis, variant, detailed, np.random.default_rng(seed ^ 0x672B)
    )
    season = feather_sprays(meshes, shoots, detailed)
    if leaf_on:
        grouped_feathers(meshes, shoots, np.random.default_rng(seed ^ 0x38AB))
        if detailed:
            needle_rows(meshes, *season)
    result = {
        name: (
            np.asarray(vertices, dtype=np.float32),
            np.asarray(faces, dtype=np.int32),
        )
        for name, (vertices, faces) in meshes.items()
    }
    return result, CROWN_RESERVATION_M[variant]


@cache
def dwarf_pond_cypress(variant, detailed, *, leaf_on):
    seed = 0x2633 + 163 * variant
    meshes = MeshBuffers()
    bole, t, axis = fluted_bole(
        variant, detailed, np.random.default_rng(seed), dwarf=True
    )
    meshes.add(BARK, bole["vertices"], bole["faces"])
    shoots = dwarf_limbs(
        meshes, t, axis, variant, detailed, np.random.default_rng(seed ^ 0x672B)
    )
    if leaf_on:
        pond_cypress_leaves(meshes, shoots, detailed)
    return {
        name: (
            np.asarray(vertices, dtype=np.float32),
            np.asarray(faces, dtype=np.int32),
        )
        for name, (vertices, faces) in meshes.items()
    }, DWARF_RESERVATION_M[variant]
