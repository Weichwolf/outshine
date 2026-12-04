"""Procedural submerged shoots in metres, with the bed contact at the origin."""

from dataclasses import replace
from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation import Blade, Shoot
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.plants.carpophyllum import maschalocarpum
from outshine.vegetation.plants.halodule import wrightii
from outshine.vegetation.plants.oceana import serrulata
from outshine.vegetation.plants.posidonia import oceanica
from outshine.vegetation.plants.potamogeton import illinoensis
from outshine.vegetation.plants.syringodium import isoetifolium
from outshine.vegetation.plants.thalassia import testudinum

SEAGRASS = {
    recipe.MATERIAL: recipe.shoot
    for recipe in (testudinum, wrightii, oceanica, serrulata, isoetifolium)
}
DISTANT_SEAGRASS = frozenset((serrulata.MATERIAL, isoetifolium.MATERIAL))
ROCK_ALGAE = {maschalocarpum.TAXON_ID: maschalocarpum}
DISTANT_SUBMERGED_FORMS = DISTANT_SEAGRASS | ROCK_ALGAE.keys()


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
def submerged_shoot(form, variant, *, detailed=True):
    rng = np.random.default_rng(971 + variant)
    if form in ROCK_ALGAE:
        return ROCK_ALGAE[form].thallus(rng, detailed=detailed, juvenile=variant in (2, 5))
    if form in DISTANT_SEAGRASS:
        return SEAGRASS[form](rng, detailed=detailed)
    if form in SEAGRASS:
        return SEAGRASS[form](rng)
    if form == illinoensis.TAXON_ID:
        shoot = illinoensis.shoot(rng, variant)
        leaf = shoot.blade.mesh(7)
        return assemble_shoot(
            illinoensis.LEAF,
            shoot,
            (leaf["vertices"], leaf["faces"]),
            rng,
            stem_material=illinoensis.STEM,
        )
    variation = rng.uniform(0.81, 1.19)
    if form == "stonewort":
        return stonewort_colony(variant, variation, rng, detailed)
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
    else:
        raise ValueError(f"unknown submerged growth form {form}")
    return assemble_shoot(form, shoot, leaf, rng)


def thin_branchlet(length, radius, bend):
    # Two tapered ribbons keep the fine branchlets readable across viewing angles.
    t = np.array([0.0, 0.48, 0.79, 1.0])
    center, _, lateral, normal = arc_frame(length, bend, 0, t)
    widths = radius * np.array([1.0, 0.77, 0.40])[:, None]
    sides = np.stack((lateral[:-1], normal[:-1])) * widths
    pairs = np.stack((center[:-1] - sides, center[:-1] + sides), axis=2).reshape(
        2, 6, 3
    )
    ribbons = np.concatenate((pairs, np.broadcast_to(center[-1], (2, 1, 3))), axis=1)
    faces = np.array(((0, 1, 2), (1, 3, 2), (2, 3, 4), (3, 5, 4), (4, 5, 6)))
    return ribbons.reshape(14, 3), np.concatenate((faces, faces + 7))


def stonewort_branchlet(scale, detailed):
    mesh = MeshBuffers()
    length, bend = 0.051, 0.43
    mesh.add("branchlet", *thin_branchlet(length, 0.0011, bend))
    if not detailed:
        vertices, faces = mesh["branchlet"]
        return np.asarray(vertices) * scale, np.asarray(faces)
    for along, direction in ((0.42, 1), (0.62, -1)):
        center, _, _, _ = arc_frame(length, bend, 0, along)
        vertices, faces = thin_branchlet(0.016, 0.00059, 0.15)
        phase = direction * 0.66
        c, s = np.cos(phase), np.sin(phase)
        turn = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
        mesh.add("branchlet", vertices @ turn.T + center, faces)
    vertices, faces = mesh["branchlet"]
    return np.asarray(vertices) * scale, np.asarray(faces)


def stonewort_colony(variant, variation, rng, detailed):
    main = Shoot(
        seed=variant,
        length=0.28 * variation,
        bend=rng.uniform(0.29, 0.50),
        internode=0.044,
        first=0.08,
        last=0.95,
        arrangement="whorled",
        whorl=6,
        leaf_angle=0.76,
    )
    leaf = stonewort_branchlet(variation, detailed)
    mesh = MeshBuffers()
    for name, part in assemble_shoot("stonewort", main, leaf, rng).items():
        mesh.add(name, *part)
    for i in range(2 + variant % 2):
        along = rng.uniform(0.07, 0.19)
        origin, _, _, _ = arc_frame(main.length, main.bend, 0, along)
        root = origin[[0, 2, 1]] * [1, -1, 1]
        shoot = replace(
            main,
            seed=variant * 5 + i,
            length=main.length * rng.uniform(0.53, 0.83),
            bend=rng.uniform(0.28, 0.65),
            internode=0.042,
            leaf_angle=rng.uniform(0.66, 0.97),
        )
        tilt = rng.uniform(0.29, 0.57)
        c, s = np.cos(tilt), np.sin(tilt)
        lean = np.array(((c, 0, s), (0, 1, 0), (-s, 0, c)))
        yaw = 2.40 * i + rng.uniform(-0.35, 0.35)
        c, s = np.cos(yaw), np.sin(yaw)
        turn = np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))
        for name, (vertices, faces) in assemble_shoot(
            "stonewort", shoot, leaf, rng
        ).items():
            mesh.add(name, vertices @ (turn @ lean).T + root, faces)
    return {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in mesh.items()}


def assemble_shoot(form, shoot, leaf, rng, *, stem_material="submerged stems"):
    stem = axis_mesh(shoot.length, shoot.bend, 0.00195, 0.00060, 7, 4)
    mesh = MeshBuffers()
    mesh.add(stem_material, stem["vertices"], stem["faces"])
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
