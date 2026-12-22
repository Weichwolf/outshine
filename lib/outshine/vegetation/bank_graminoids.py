"""Generic bank plants in root-local metres with shared clearance across views."""

from functools import cache, partial

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation import Blade, Shoot
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import blade_mesh_batch
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.template_cache import template_meshes

REED_FORMS = 12


def sedge(detailed=True):
    mesh = graminoid_tuft_mesh(2491, blades=14, segments=3 if detailed else 2)
    return {"bank sedge": (mesh["vertices"] * [1.6, 1.6, 0.93], mesh["faces"])}


def reed_shoot(meshes, rng, length, phase, flowering, detailed):
    bend = rng.uniform(0.08, 0.36)
    lean = rng.uniform(0.015, 0.15)
    upright = Rotation.from_euler("ZX", (phase, np.pi / 2 - lean)).as_matrix()

    # Attach blades to the straight segments of the rendered culm at both levels.
    segments = 6
    centres = arc_frame(length, bend, 0, np.linspace(0, 1, segments + 1))[0]

    def add(name, blades, samples, stations, frames):
        part = blade_mesh_batch(blades, samples)
        u = stations * segments
        i = np.minimum(u.astype(int), segments - 1)
        origins = centres[i] + (u - i)[:, None] * (centres[i + 1] - centres[i])
        vertices = part["vertices"].reshape(len(blades), -1, 3)
        vertices = vertices @ np.swapaxes(frames, 1, 2) + origins[:, None, :]
        meshes.add(name, vertices.reshape(-1, 3) @ upright.T, part["faces"])

    culm = axis_mesh(length, bend, 0.005, 0.0018, segments, 5 if detailed else 3)
    meshes.add("reed culms", culm["vertices"] @ upright.T, culm["faces"])
    shoot = Shoot(
        seed=int(rng.integers(2**32)),
        length=length,
        bend=bend,
        internode=length / 9,
        first=0.14,
        last=0.80 if flowering else 0.96,
        arrangement="distichous",
        leaf_angle=rng.uniform(0.55, 0.92),
    )
    leaves = shoot.detail(shoot.count)
    # Upper blades are shorter and more upright than the older leaves below.
    blades = [
        Blade(
            length=rng.uniform(0.35, 0.51) * (1.15 - 0.55 * t),
            width=rng.uniform(0.023, 0.038),
            lobes=0,
            widest=0.25,
            base_fill=0.48,
            bend=-(1.5 - 1.2 * t) * rng.uniform(0.75, 1.15),
            twist=rng.uniform(-0.85, 0.85),
            fold=0.24,
            petiole=0,
        )
        for t in leaves["stem_parameter"]
    ]
    add("reed leaves", blades, 5 if detailed else 2, leaves["stem_parameter"], leaves["frames"])

    if not flowering:
        return
    stations = np.linspace(0.86, 1, 11)
    _, tangent, lateral, normal = arc_frame(length, bend, 0, stations)
    plumes, frames = [], []
    for i in range(len(stations)):
        angle = i * 2.4
        radial = np.cos(angle) * lateral[i] + np.sin(angle) * normal[i]
        spread = rng.uniform(0.28, 0.58)
        axis = np.cos(spread) * tangent[i] + np.sin(spread) * radial
        side = np.cross(radial, tangent[i])
        frame = np.stack((side, axis, np.cross(side, axis)), axis=1)
        plume = Blade(
            length=(0.16 - 0.009 * i) * rng.uniform(0.8, 1.2),
            width=0.014,
            lobes=0,
            widest=0.62,
            bend=0.26,
            fold=0.5,
            petiole=0,
        )
        plumes.append(plume)
        frames.append(frame)
    add("reed seed heads", plumes, 3 if detailed else 2, stations, frames)


def reed(form=0, detailed=True):
    rng = np.random.default_rng(91 + form)
    meshes = MeshBuffers()
    for i in range(3):
        length = rng.uniform(1.24, 1.60) * (1 - 0.16 * i)
        phase = i * 2.4 + rng.uniform(-0.55, 0.55)
        reed_shoot(meshes, rng, length, phase, i == 0 and form % 2 == 0, detailed)
    meshes.pack()
    return meshes


@cache
def bank_form(form):
    build = sedge if form < 0 else partial(reed, form)
    levels = tuple(
        template_meshes("bank-graminoid-v1", (int(form), detail), partial(build, detail))
        for detail in (True, False)
    )
    radius = max(
        np.linalg.norm(v[:, :2], axis=1).max()
        for meshes in levels
        for v, _ in meshes.values()
    )
    return levels, radius
