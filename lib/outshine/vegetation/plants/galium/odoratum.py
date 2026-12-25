"""Vegetative shoots of sweet woodruff with quadrangular stems and whorled leaves."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh

TAXON_ID = "outshine:taxon:wcvp:87028"
LEAF = "sweet woodruff leaf"
STEM = "sweet woodruff stem"
MATERIALS = {
    LEAF: PlantMaterial((0.069, 0.171, 0.038), 0.63, transmission=0.29, detail="leaf"),
    STEM: PlantMaterial((0.085, 0.116, 0.045), 0.71),
}

STEM_HEIGHT_M = (0.13, 0.24)
STEM_SIDES = 4
LEAF_LENGTH_M = (0.022, 0.050)
OUTLINE = np.array([
    (0, 0, 0), (0.067, 0.25, 0.018), (0.14, 0.57, 0.007),
    (0.078, 0.82, -0.02), (0, 1, -0.064), (-0.076, 0.82, -0.021),
    (-0.13, 0.55, 0.006), (-0.067, 0.23, 0.016),
])
LEAF_POINTS = np.vstack((OUTLINE, (0.0, 0.52, 0.049)))
LEAF_FACES = np.column_stack((np.full(8, 8), np.arange(8), np.roll(np.arange(8), -1)))
LEAF_FOLD = {"root": 0, "tip": 4, "length": 1., "shoulder": .50, "bend": .5}
PROBE_OUTLINE = (0, 2, 3, 4, 5, 6)


@cache
def geometry():
    mesh = MeshBuffers()
    random = np.random.default_rng(0x87028)
    # Each offset is a short rhizomatous shoot within a local colony.
    for i in range(6):
        height = random.uniform(*STEM_HEIGHT_M)
        heading = i * 2.39996
        base = random.uniform(0.034, 0.109) * np.array([np.cos(heading), np.sin(heading), 0.0])
        lean = random.uniform(0.06, 0.40)
        turn = Rotation.from_euler("ZY", (heading, lean))
        stem = axis_mesh(height, 0.0, 0.0013, 0.00054, 2, STEM_SIDES)
        mesh.add(STEM, turn.apply(stem["vertices"][:, [0, 2, 1]] * (1, -1, 1)) + base, stem["faces"])
        for node, proportion in enumerate((0.36, 0.54, 0.72, 0.91)):
            hub = base + turn.apply((0, 0, proportion * height))
            count = int(random.integers(6, 9))
            angles = (np.arange(count) + 0.45 * node) * (2 * np.pi / count)
            for angle in angles:
                length = random.uniform(*LEAF_LENGTH_M) * (1.0 - 0.075 * node)
                orientation = Rotation.from_euler(
                    "ZX", (angle + random.uniform(-0.13, 0.13), random.uniform(-0.37, 0.25)),
                )
                points = turn.apply(orientation.apply(LEAF_POINTS * length)) + hub
                mesh.add(LEAF, points, LEAF_FACES)
    return {key: (np.asarray(v), np.asarray(f, dtype=np.int32)) for key, (v, f) in mesh.items()}
