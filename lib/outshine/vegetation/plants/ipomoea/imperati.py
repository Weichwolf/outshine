"""Sand-rooting runners with alternate, narrowly oblong leathery blades."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import Blade
from outshine.vegetation.waterline_plants import tube

TAXON_ID = "outshine:taxon:wcvp:481365"
PROFILE = "ipomoea-imperati-1"
RUNNER = "ipomoea imperati runner"
LEAF = "ipomoea imperati leaf"
YOUNG = "ipomoea imperati young leaf"
MATERIALS = {
    RUNNER: PlantMaterial((0.137, 0.113, 0.047), 0.87),
    LEAF: PlantMaterial((0.088, 0.168, 0.046), 0.55, transmission=0.19, smooth=True),
    YOUNG: PlantMaterial((0.152, 0.203, 0.062), 0.57, transmission=0.17, smooth=True),
}


@cache
def creeper(variant, detailed):
    rng = np.random.default_rng(481365 + variant)
    meshes = MeshBuffers()
    arms = 3 + variant % 2
    bearing = rng.uniform(0, 2 * np.pi)
    for arm in range(arms):
        bearing += 2.4 + rng.uniform(-0.5, 0.5)
        along = np.array((np.cos(bearing), np.sin(bearing), 0))
        across = np.array((-along[1], along[0], 0))
        length = rng.uniform(0.19, 0.46)
        station = np.r_[0, np.cumsum(rng.uniform(0.034, 0.066, 1 + int(length / 0.053)))]
        bend = rng.uniform(-0.095, 0.095) * np.sin(4 * station / station[-1]) ** 2
        nodes = station[:, None] * along + bend[:, None] * across
        nodes[:, 2] = 0.018 + 0.012 * np.sin(10 * station / station[-1]) ** 2
        nodes[0, 2] = 0
        if detailed:
            laterals = np.cross((0, 0, 1), np.gradient(nodes, axis=0))
            laterals /= np.linalg.norm(laterals, axis=1, keepdims=True)
            tube(
                meshes, RUNNER, nodes, np.linspace(0.0021, 0.0010, len(nodes)),
                sides=4, lateral=laterals,
            )
        for index, node in enumerate(nodes[1:]):
            angle = bearing + (-1) ** index * rng.uniform(0.75, 1.65)
            size = rng.uniform(0.029, 0.057)
            petiole = rng.uniform(0.018, 0.032)
            lift = rng.uniform(0.013, 0.026)
            if not detailed and index % 2 == 0 and index < len(nodes) - 2:
                continue
            blade = Blade(
                length=size, width=size * 0.39, widest=0.54, base_fill=0.22,
                bend=0.16, fold=0.31, lobes=0, lobe_depth=0, petiole=0,
            ).mesh(5 if detailed else 2)
            s, c = np.sin(angle), np.cos(angle)
            direction = np.array((c, s, 0))
            tip = node + petiole * direction + (0, 0, lift)
            if detailed:
                tube(
                    meshes, RUNNER, np.array((node, tip)), np.array((0.0014, 0.0008)),
                    sides=4, lateral=np.array(((-s, c, 0), (-s, c, 0))),
                )
            rotation = np.array(((s, -c, 0), (c, s, 0), (0, 0, 1)))
            material = YOUNG if index == len(nodes) - 2 else LEAF
            meshes.add(material, blade["vertices"] @ rotation + tip, blade["faces"])
    geometry = {
        name: (np.asarray(points, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (points, faces) in meshes.items()
    }
    return geometry, max(np.linalg.norm(v[:, :2], axis=1).max() for v, _ in geometry.values())
