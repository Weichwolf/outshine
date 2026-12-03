"""Drooping, entire strap fronds of the African epiphytic spleenwort."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade

TAXON_ID = "outshine:taxon:wcvp:3145672"
LAMINA = "Asplenium africanum frond"
COSTA = "Asplenium africanum costa"
VARIANTS = 8

MATERIALS = {
    LAMINA: PlantMaterial((0.063, 0.174, 0.043), 0.55, transmission=0.27),
    COSTA: PlantMaterial((0.127, 0.219, 0.057), 0.66, transmission=0.20),
}


def costa(blade):
    along = np.linspace(0, 0.97, 14)
    side = np.array([-1, 1])
    cross = (0.068 - 0.043 * along[:, None]) * side
    points, normals, _ = blade.evaluate(along[:, None], cross, side)
    nodes = np.arange(points.shape[0] * 2).reshape(-1, 2)
    sections = np.column_stack((nodes[:-1, 0], nodes[1:, 0], nodes[1:, 1], nodes[:-1, 1]))
    faces = sections[:, [0, 2, 1, 0, 3, 2]].reshape(-1, 3)
    return (points + 0.00045 * normals).reshape(-1, 3), faces


@cache
def rosette(variant):
    """Build a short-rhizome tuft facing out from a vertical support."""
    rng = np.random.default_rng(0xA5A7 + variant)
    meshes = MeshBuffers()
    count = int(rng.integers(5, 9))
    for angle in np.linspace(-1.07, 1.07, count) + rng.uniform(-0.11, 0.11, count):
        length = rng.uniform(0.30, 0.78)
        blade = Blade(
            length=length,
            width=np.clip(length * rng.uniform(0.062, 0.110), 0.023, 0.075),
            widest=rng.uniform(0.49, 0.64),
            base_fill=0.11,
            lobes=0,
            bend=rng.uniform(-1.47, -0.83),
            fold=rng.uniform(0.13, 0.27),
            twist=rng.uniform(-0.33, 0.33),
            petiole=rng.uniform(0.038, 0.096),
        )
        lift = rng.uniform(0.08, 0.30)
        sine, cosine = np.sin(angle), np.cos(angle)
        across = np.array([cosine, -sine, 0.0])
        axis = np.array([sine * np.cos(lift), cosine * np.cos(lift), np.sin(lift)])
        frame = np.stack((across, axis, np.cross(across, axis)))
        leaf = blade.mesh(13, 2)
        rib, faces = costa(blade)
        shift = [0, blade.petiole, 0]
        meshes.add(LAMINA, (leaf["vertices"] + shift) @ frame, leaf["faces"])
        meshes.add(COSTA, (rib + shift) @ frame, faces)
    return {name: (np.asarray(vertices), np.asarray(faces)) for name, (vertices, faces) in meshes.items()}
