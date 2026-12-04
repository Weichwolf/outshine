"""Low, branching culms and narrow leaves of Yushan cane on exposed slopes."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_members import circular_sweep
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade

TAXON_ID = "outshine:taxon:wcvp:450297"
PROFILE = "yushania-niitakayamensis-1"
CULM = "yushan cane culm"
LEAVES = "yushan cane green leaves"
CURED = "yushan cane cured leaves"
MATERIALS = {
    CULM: PlantMaterial((0.123, 0.136, 0.051), 0.73),
    LEAVES: PlantMaterial(
        (0.120, 0.171, 0.044),
        0.62,
        transmission=0.23,
        backface=(0.158, 0.200, 0.071),
        smooth=True,
    ),
    CURED: PlantMaterial((0.308, 0.232, 0.099), 0.78, transmission=0.12, smooth=True),
}


@cache
def clump(variant, detail):
    rng = np.random.default_rng(450297 + variant)
    meshes = MeshBuffers()
    for culm in range(7):
        bearing = culm * 2.39996 + rng.uniform(-0.28, 0.28)
        outward = np.array([np.cos(bearing), np.sin(bearing), 0.0])
        lateral = np.array([-outward[1], outward[0], 0.0])
        height = rng.uniform(0.28, 0.46)
        base = rng.uniform(0.024, 0.105) * outward
        nodes = np.linspace(0, 1, 6)
        stem = base + (0.105 * nodes**2)[:, None] * outward
        stem[:, 2] = height * nodes
        radius = rng.uniform(0.0020, 0.0033) * (1 - 0.76 * nodes)
        if detail == 2:
            # The lower stations form the bare part of the segmented culm.
            circular_sweep(meshes, stem, lateral, radius[:, None, None], CULM, sides=5)
        for node in (2, 3, 4, 5):
            branch_angle = bearing + ((node % 2) * 2 - 1) * rng.uniform(0.46, 0.94)
            direction = np.array([np.cos(branch_angle), np.sin(branch_angle), 0.0])
            delta = rng.uniform(0.053, 0.102) * direction + (0, 0, 0.020)
            if detail == 2:
                branch_lateral = np.array([-direction[1], direction[0], 0.0])
                circular_sweep(
                    meshes,
                    np.stack((stem[node], stem[node] + delta)),
                    branch_lateral,
                    0.00095,
                    CULM,
                    sides=4,
                )
            for leaf in range(6):
                angle = branch_angle + (2 * (leaf % 2) - 1) * rng.uniform(0.48, 1.05)
                pitch = rng.uniform(-0.13, 0.64)
                length = rng.uniform(0.049, 0.121)
                width = rng.uniform(0.005, 0.012)
                dry = rng.random() < (0.26 if node == 2 else 0.09)
                if detail == 0 and (leaf not in (1, 4) or node == 3):
                    continue
                if detail == 1 and leaf % 2 == 0:
                    continue
                blade = Blade(
                    length=length,
                    width=width * (4.2, 2.23, 1.0)[detail],
                    widest=0.41,
                    lobes=0,
                    bend=-0.29,
                    fold=0.17,
                    twist=0.04,
                    petiole=0.0,
                ).mesh(2 + (detail == 2))
                x, forward, rise = blade["vertices"].T
                reach = forward * np.cos(pitch) - rise * np.sin(pitch)
                z = forward * np.sin(pitch) + rise * np.cos(pitch)
                vertices = (
                    np.column_stack(
                        (
                            x * np.sin(angle) + reach * np.cos(angle),
                            -x * np.cos(angle) + reach * np.sin(angle),
                            z,
                        )
                    )
                    + stem[node]
                    + (leaf + 1) / 6 * delta
                )
                meshes.add(CURED if dry else LEAVES, vertices, blade["faces"])
    return {
        name: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (vertices, faces) in meshes.items()
    }
