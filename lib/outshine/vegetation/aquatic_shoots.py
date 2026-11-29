"""Procedural submerged shoots in metres, with the bed contact at the origin."""

from functools import cache

import numpy as np

from outshine.vegetation import Blade, Shoot
from outshine.vegetation.axis_surface import axis_mesh
from outshine.world.mesh import Meshes


def milfoil_leaf():
    # Narrow paired pinnae with a curved rachis and a bare petiole at the base.
    t = np.linspace(0.12, 0.92, 10)
    bases = np.column_stack((np.zeros_like(t), 0.048 * t, -0.015 * t**2))
    tip = np.array([0, 0.049, -0.015])
    midrib = np.array(
        [[0, 0, 0], [-0.00074, 0.018, -0.003], [0.00074, 0.018, -0.003], tip]
    )
    pair = np.repeat(bases[:, None, :], 2, axis=1)
    lateral = np.sin(np.pi * (0.08 + 0.92 * t))[:, None] * [-0.017, 0.017]
    direction = np.stack(
        (lateral, np.abs(lateral) * 0.51, np.abs(lateral) * -0.20), axis=-1
    )
    across = np.stack(
        (direction[..., 1], -direction[..., 0], np.zeros_like(lateral)), axis=-1
    )
    across *= 0.00078 / np.linalg.norm(across, axis=-1, keepdims=True)
    centre = pair + 0.37 * direction
    pinnae = np.stack(
        (pair, centre - across, centre + across, pair + direction), axis=2
    )
    strips = np.concatenate((midrib[None, :, :], pinnae.reshape(-1, 4, 3)))
    indices = 4 * np.arange(len(strips))[:, None, None]
    faces = indices + np.array(((0, 2, 1), (1, 2, 3)))
    return strips.reshape(-1, 3), faces.reshape(-1, 3)


@cache
def submerged_shoot(form, variant):
    rng = np.random.default_rng(971 + variant)
    variation = rng.uniform(0.81, 1.19)
    blade = Blade(
        length=0.092 * variation,
        width=0.016,
        widest=0.49,
        lobes=6,
        lobe_depth=0.23,
        base_fill=0.14,
        bend=-0.72,
        fold=0.27,
        twist=0.63,
        petiole=0.002,
    )
    if form == "milfoil":
        shoot = Shoot(
            seed=variant,
            length=0.50 * variation,
            bend=rng.uniform(0.39, 0.73),
            internode=0.040,
            first=0.125,
            last=0.98,
            arrangement="whorled",
            whorl=4,
            leaf_angle=1.13,
            blade=blade,
        )
        vertices, faces = milfoil_leaf()
        leaf = vertices * variation, faces
    elif form == "pondweed":
        shoot = Shoot(
            seed=variant,
            length=0.37 * variation,
            bend=rng.uniform(0.45, 0.80),
            internode=0.040,
            first=0.115,
            last=0.97,
            leaf_angle=1.20,
            blade=blade,
        )
        mesh = blade.mesh(15)
        vertices = mesh["vertices"].copy()
        t, u = mesh["parameters"].T
        vertices[:, 2] += 0.0022 * u**2 * np.sin(t * 11 * np.pi) * np.sin(t * np.pi)
        leaf = vertices, mesh["faces"]
    elif form == "stonewort":
        shoot = Shoot(
            seed=variant,
            length=0.18 * variation,
            bend=0.23,
            internode=0.034,
            first=0.15,
            last=0.95,
            arrangement="whorled",
            whorl=7,
            leaf_angle=0.87,
            blade=blade,
        )
        leaf = stonewort_branchlet(variation)
    else:
        raise ValueError(f"unknown submerged growth form {form}")
    return assemble_shoot(form, shoot, leaf, rng)


def stonewort_branchlet(scale):
    limb = axis_mesh(0.041, 0.26, 0.00082, 0.00024, 3, 3)
    spur = axis_mesh(0.010, 0.18, 0.00041, 0.00013, 2, 3)
    mesh = Meshes()
    mesh.add("branchlet", limb["vertices"], limb["faces"])
    for along, direction in ((0.022, 1), (0.028, -1)):
        vertices = spur["vertices"][:, [1, 0, 2]] * [direction, -direction, 1]
        mesh.add("branchlet", vertices + (0, along, 0.0001), spur["faces"])
    vertices, faces = mesh["branchlet"]
    return np.asarray(vertices) * scale, np.asarray(faces)


def assemble_shoot(form, shoot, leaf, rng):
    stem = axis_mesh(shoot.length, shoot.bend, 0.00195, 0.00060, 7, 4)
    mesh = Meshes()
    mesh.add("submerged stems", stem["vertices"], stem["faces"])
    verts, faces = leaf
    attachments = shoot.detail(shoot.count)
    for origin, frame, along in zip(
        attachments["nodes"],
        attachments["frames"],
        attachments["stem_parameter"],
        strict=True,
    ):
        spread = rng.uniform(0.81, 1.21) * (0.65 + 0.40 * np.sin(np.pi * along / 1.3))
        twist = rng.uniform(-0.59, 0.59)
        sine, cosine = np.sin(twist), np.cos(twist)
        roll = np.array(((cosine, 0, sine), (0, 1, 0), (-sine, 0, cosine)))
        mesh.add(form, spread * verts @ roll.T @ frame.T + origin, faces)
    return {
        name: (np.asarray(vertices)[:, [0, 2, 1]] * [1, -1, 1], np.asarray(faces))
        for name, (vertices, faces) in mesh.items()
    }
