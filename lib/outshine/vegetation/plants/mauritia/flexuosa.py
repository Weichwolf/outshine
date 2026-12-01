"""Buriti with a solitary ringed stem and costapalmate leaves."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.plants._pinnate_palm import stipe_mesh

TAXON_ID = "outshine:taxon:wcvp:122230"
PROFILE = "mauritia-flexuosa-1"
STIPE = "buriti stipe"
SCARS = "buriti leaf scars"
PETIOLE = "buriti petiole"
FANS = "buriti fan leaves"

MATERIALS = {
    STIPE: PlantMaterial((0.224, 0.210, 0.178), 0.86),
    SCARS: PlantMaterial((0.126, 0.111, 0.086), 0.89),
    PETIOLE: PlantMaterial((0.214, 0.239, 0.098), 0.77),
    FANS: PlantMaterial(
        (0.090, 0.164, 0.043),
        0.64,
        transmission=0.22,
        backface=(0.156, 0.231, 0.084),
    ),
}


def folded_fan(count, radius, age, phase):
    angles = np.linspace(-1.63, 1.63, count)
    radial = np.stack((np.sin(angles), np.cos(angles), np.zeros_like(angles)), axis=1)
    sides = np.stack((np.cos(angles), -np.sin(angles), np.zeros_like(angles)), axis=1)
    span = (
        radius
        * (0.64 + 0.36 * np.cos(angles * 0.87))
        * (0.97 + 0.07 * np.sin(angles * 23 + phase))
    )
    t = np.array((0.035, 0.29, 0.60, 0.83, 1.0))
    xy = (span[:, None] * t)[:, :, None] * radial[:, None, :]
    # The costa raises the centre. Distal divisions bend after the ribs spread.
    xy[:, :, 2] = (
        0.27 * np.sin(np.pi * t)[None, :] * np.cos(angles)[:, None]
        - (0.26 + 0.41 * age) * t[None, :] ** 2.9
        - 0.12 * (np.sin(angles)[:, None] * t) ** 2
    )
    width = span[:, None] * np.sin(1.63 / (count - 1)) * t
    width *= np.array((1.05, 0.98, 0.90, 0.65, 0.05))
    lateral = width[:, :, None] * sides[:, None, :]
    ridge = xy.copy()
    ridge[:, :, 2] += 0.52 * width
    vertices = np.stack((xy - lateral, ridge, xy + lateral), axis=2)
    i = (3 * np.arange(len(t) - 1))[:, None] + np.arange(2)
    panel = np.stack((i, i + 1, i + 4, i, i + 4, i + 3), axis=-1).reshape(-1, 3)
    starts = 3 * len(t) * np.arange(count)
    faces = panel[None] + starts[:, None, None]
    inner_edges = (starts[:, None, None] + np.array(((1, 0), (2, 1)))).reshape(-1, 2)
    bases = np.column_stack(
        (np.full(len(inner_edges), vertices.size // 3), inner_edges)
    )
    return np.vstack((vertices.reshape(-1, 3), np.zeros(3))), np.vstack(
        (faces.reshape(-1, 3), bases)
    )


@cache
def buriti(variant, detailed):
    rng = np.random.default_rng((0xB071, variant))
    height = (7.4, 11.3, 15.8, 19.7)[variant]
    radius = (0.16, 0.19, 0.22, 0.24)[variant]
    count = (13, 16, 17, 18)[variant]
    meshes = MeshBuffers()
    stem = stipe_mesh(
        meshes,
        height,
        radius,
        rng.uniform(-0.021, 0.021, 2) * height,
        rng.uniform(-0.009, 0.009, 2) * height,
        detailed,
        rng,
        bark=STIPE,
        leaf_scars=SCARS,
        spacing=(0.16, 0.32),
        top_taper=0.13,
        shoulder_width=0.05,
        measured_dbh=True,
    )
    for index, age in enumerate(np.linspace(0.0, 1.0, count)):
        azimuth = index * 2.39996 + rng.uniform(-0.16, 0.16)
        tilt = 1.14 - 1.23 * age + rng.uniform(-0.13, 0.13)
        length = rng.uniform(1.60, 2.58) * (0.71 + 0.30 * age)
        bend = -0.10 - 0.24 * age
        rotation = Rotation.from_euler("ZX", (azimuth, tilt))
        origin = stem + np.array(
            [-radius * np.sin(azimuth), radius * np.cos(azimuth), -0.45 * age]
        )
        stalk = axis_mesh(length, bend, 0.033, 0.013, 8 if detailed else 4, 6)
        meshes.add(PETIOLE, rotation.apply(stalk["vertices"]) + origin, stalk["faces"])
        end, tangent, side, normal = arc_frame(length, bend, 0.0, 1.0)
        divisions = int(rng.integers(51, 71))
        fan, faces = folded_fan(
            divisions if detailed else 22,
            rng.uniform(1.85, 2.40),
            age,
            rng.uniform(0.0, 2 * np.pi),
        )
        frame = np.column_stack((side, tangent, normal))
        meshes.add(FANS, rotation.apply(fan @ frame.T + end) + origin, faces)
    products = {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}
    reach = max(
        np.linalg.norm(vertices[:, :2], axis=1).max()
        for vertices, _ in products.values()
    )
    return products, reach
