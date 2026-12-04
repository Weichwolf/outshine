"""Seashore paspalum with creeping runners and clusters of ascending leaves."""

from dataclasses import replace
from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.emergent_mesh import attach_shoot
from outshine.vegetation.graminoid import GRAMINOID_BLADE

TAXON_ID = "outshine:taxon:wcvp:432445"
LEAF = "seashore paspalum leaves"
DRY = "seashore paspalum cured leaves"
RACEME = "seashore paspalum paired racemes"
MATERIALS = {
    LEAF: PlantMaterial((0.228, 0.314, 0.109), 0.69, transmission=0.29),
    DRY: PlantMaterial((0.407, 0.329, 0.153), 0.81, transmission=0.15),
    RACEME: PlantMaterial((0.330, 0.289, 0.124), 0.77),
}
VARIANTS = 12


def flowering_shoot(shapes, base, bearing):
    stem = axis_mesh(0.33, 0.19, 0.0014, 0.0007, 3, 3)
    frame = Rotation.from_euler("ZX", (bearing, np.pi / 2))
    vertices = frame.apply(stem["vertices"]) + base
    shapes.add(LEAF, vertices, stem["faces"])
    tip = vertices[-1]
    for side in (-1, 1):
        raceme = axis_mesh(0.044, 0.37, 0.0019, 0.0007, 3, 4)
        branch = Rotation.from_euler("ZX", (bearing + side * np.pi / 2, 0.72))
        shapes.add(RACEME, branch.apply(raceme["vertices"]) + tip, raceme["faces"])


@cache
def mat(variant, detailed):
    rng = np.random.default_rng(0x194F + 61 * variant)
    shapes = MeshBuffers()
    arms = 5
    extent = 0.33 + 0.17 * variant / (VARIANTS - 1)
    for arm in range(arms):
        bearing = arm * 2 * np.pi / arms + rng.uniform(-0.36, 0.36)
        length = extent * rng.uniform(0.67, 1.12)
        radial = np.array([np.cos(bearing), np.sin(bearing), 0.0])
        lateral = np.array([-radial[1], radial[0], 0.0])
        bend = rng.uniform(-0.22, 0.22) * length
        if detailed:
            runner = axis_mesh(length, 2 * bend / length, 0.0016, 0.0011, 3, 3)
            frame = Rotation.from_euler("Z", bearing)
            shapes.add(LEAF, frame.apply(runner["vertices"]) + [0., 0., 0.008], runner["faces"])
        for i, station in enumerate((0.14, 0.47, 0.80, 1.0)):
            base = radial * (length * station) + lateral * (bend * station**2)
            stem_height = (0.072 + 0.20 * (1 - station**1.4)) * rng.uniform(0.76, 1.28)
            cured = (2 * arm + i + variant) % 8 < 2
            for k, node in enumerate(np.linspace(0.22, 0.94, 5)):
                heading = bearing + (-1)**k * (0.68 + rng.uniform(0.10, 0.72))
                climb = rng.uniform(0.29, 0.96)
                blade = replace(
                    GRAMINOID_BLADE,
                    length=rng.uniform(0.074, 0.151) * (1.04 - 0.13 * node),
                    width=rng.uniform(0.0037, 0.0067),
                    bend=rng.uniform(0.30, 0.96) + 0.17 * cured,
                    fold=rng.uniform(0.16, 0.31),
                )
                if not detailed and (k % 2 or (i == 0 and arm % 2)):
                    continue
                leaf = blade.mesh(4 if detailed else 2, across=1)
                angle = Rotation.from_euler("ZX", (heading, climb))
                anchor = base + 0.065 * node**2 * radial + [0., 0., stem_height * node]
                material = DRY if cured or (k == 0 and i % 2 == 0) else LEAF
                shapes.add(material, angle.apply(leaf["vertices"]) + anchor, leaf["faces"])
            if detailed:
                stem = axis_mesh(stem_height, -0.4, 0.00135, 0.0006, 2, 3)
                frame = Rotation.from_euler("ZX", (bearing, np.pi / 2))
                shapes.add(DRY if cured else LEAF, frame.apply(stem["vertices"]) + base, stem["faces"])
        if detailed and (arm == 1 and variant % 4 == 0):
            flowering_shoot(shapes, radial * (0.22 * length), bearing)
    mesh = {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in shapes.items()}
    spread = max(np.linalg.norm(v[:, :2], axis=1).max() for v, _ in mesh.values())
    return mesh, spread


def shoot(above, below, root, bed, depth, size, direction, clearance, *, detailed):
    variant = min(int(size * VARIANTS), VARIANTS - 1)
    mesh, spread = mat(variant, detailed)
    if clearance >= spread:
        attach_shoot(above, below, mesh, root, bed, depth, direction)
