"""Carpophyllum maschalocarpum with flattened fronds and axillary vesicles."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import Blade
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.waterline_plants import tube, tube_cross_section, tube_indices

TAXON_ID = "outshine:taxon:worms:373377"
OVERVIEW_ERROR_M = 0.012
BLADE = "flapjack blade"
STIPE = "flapjack stipe"
VESICLE = "flapjack vesicle"
MATERIALS = {
    BLADE: PlantMaterial((0.253, 0.151, 0.035), 0.64, transmission=0.28),
    STIPE: PlantMaterial((0.163, 0.083, 0.026), 0.72),
    VESICLE: PlantMaterial((0.296, 0.177, 0.047), 0.57),
}


def axis_frame(azimuth, lean):
    across = np.array([-np.sin(azimuth), np.cos(azimuth), 0])
    direction = np.array([np.cos(azimuth), np.sin(azimuth), 0])
    tangent = direction * np.sin(lean) + [0, 0, np.cos(lean)]
    return np.column_stack((across, tangent, np.cross(across, tangent)))


@cache
def lamina(detailed):
    return Blade(
        length=1,
        width=0.26,
        widest=0.51,
        base_fill=0.16,
        lobes=2,
        lobe_depth=0.055,
        bend=0.26,
        fold=0.19,
        twist=0.13,
        petiole=0.046,
    ).mesh(7 if detailed else 2)


@cache
def vesicle_surface(sides, rings):
    along = np.linspace(0, np.pi, rings + 2)
    v = np.cos(along)
    profile = np.sin(along[1:-1]) * (1.0 + 0.16 * v[1:-1])
    circle = tube_cross_section(sides)[:, :2]
    section = profile[:, None, None] * circle
    body = np.stack(
        (
            section[..., 0],
            np.broadcast_to(v[1:-1, None], section.shape[:2]),
            section[..., 1],
        ),
        axis=-1,
    ).reshape(-1, 3)
    ring = np.arange(sides)
    end = ring + sides * (rings - 1)
    caps = np.concatenate(
        (
            np.column_stack((np.full(sides, len(body)), np.roll(ring, -1), ring)),
            np.column_stack((np.full(sides, len(body) + 1), end, np.roll(end, -1))),
        )
    )
    return np.vstack((body, [0, 1, 0], [0, -1, 0])), np.vstack(
        (
            tube_indices(rings, sides),
            caps,
        )
    )


def frond(mesh, root, frame, length, bend, radius, rng, detailed, juvenile):
    t = np.linspace(0, 1, 8 if detailed else 4)
    sides = 6 if detailed else 4
    centre, _, thin, wide = arc_frame(length, bend, 0, t)
    a, b = tube_cross_section(sides)[:, :2].T
    shape = wide[:, None] * a[:, None] + 0.30 * thin[:, None] * b[:, None]
    taper = radius * (1 - 0.84 * t)
    tube_vertices = (centre[:, None] + taper[:, None, None] * shape).reshape(-1, 3)
    mesh.add(STIPE, tube_vertices @ frame.T + root, tube_indices(len(t), sides))

    along = np.linspace(0.16, 0.95, max(4, round(length / 0.027)))
    nodes, tangent, normal, plane = arc_frame(length, bend, 0, along)
    leaf = lamina(detailed)
    bladders, bladder_faces = (
        vesicle_surface(7, 3) if detailed else vesicle_surface(4, 1)
    )
    side = rng.choice((-1, 1))
    for i, (node, axis, across, lateral) in enumerate(
        zip(nodes, tangent, normal, plane, strict=True)
    ):
        outward = (-1) ** i * side * lateral
        inclination = rng.uniform(0.34, 0.58)
        leaf_axis = np.cos(inclination) * outward + np.sin(inclination) * axis
        leaf_width = np.cross(leaf_axis, across)
        roll = rng.uniform(-0.44, 0.44)
        leaf_width = np.cos(roll) * leaf_width + np.sin(roll) * across
        basis = frame @ np.column_stack(
            (
                leaf_width,
                leaf_axis,
                np.cross(leaf_width, leaf_axis),
            )
        )
        anchor = root + frame @ (node + 0.003 * outward)
        size = rng.uniform(0.044, 0.080) * (1 - 0.32 * along[i])
        if juvenile:
            size *= 0.57
        mesh.add(BLADE, size * leaf["vertices"] @ basis.T + anchor, leaf["faces"])
        vesicle_chance = 0.09 if juvenile else 0.38
        if rng.random() < vesicle_chance and along[i] < 0.85:
            size = rng.uniform(0.0034, 0.0047)
            bladder = bladders * np.array([size, 1.53 * size, size])
            mesh.add(
                VESICLE, bladder @ basis.T + anchor + basis[:, 1] * size, bladder_faces
            )


def thallus(rng, *, detailed=True, juvenile=False):
    mesh = MeshBuffers()
    tube(
        mesh,
        STIPE,
        np.array([[0, 0, -0.002], [0, 0, 0.006], [0, 0, 0.012]]),
        np.array([0.012, 0.014, 0.006]) * (0.57 if juvenile else 1),
    )
    length = rng.uniform(0.13, 0.26) if juvenile else rng.uniform(0.40, 0.68)
    bend = rng.uniform(0.12, 0.56)
    lean = rng.uniform(0.09, 0.31)
    azimuth = rng.uniform(0, 2 * np.pi)
    primary = axis_frame(azimuth, lean)
    scale = 0.54 if juvenile else 1
    frond(
        mesh,
        np.zeros(3),
        primary,
        length,
        bend,
        0.0076 * scale,
        rng,
        detailed,
        juvenile,
    )
    count = rng.integers(1, 3) if juvenile else rng.integers(3, 5)
    sites = np.linspace(0.15, 0.57, count)
    for i, along in enumerate(sites):
        node, _, _, _ = arc_frame(length, bend, 0, along)
        branch_azimuth = azimuth + (np.pi if i % 2 else 0) + rng.uniform(-0.33, 0.33)
        branch = axis_frame(branch_azimuth, rng.uniform(0.37, 0.78))
        branch_length = length * (0.67 - 0.29 * along) * rng.uniform(0.80, 1.08)
        frond(
            mesh,
            primary @ node,
            branch,
            branch_length,
            rng.uniform(0.07, 0.60),
            0.0047 * scale,
            rng,
            detailed,
            juvenile,
        )
    return {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in mesh.items()}
