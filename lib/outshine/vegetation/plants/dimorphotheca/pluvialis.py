"""Dimorphotheca pluvialis, the white Cape rain daisy."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.flower_head import flower_disc, radial_rays

TAXON_ID = "outshine:taxon:wcvp:3087331"
LEAF = "rain daisy leaves and stems"
RAY = "rain daisy white rays"
RING = "rain daisy violet ray bases"
DISC = "rain daisy yellow disc"
MATERIALS = {
    LEAF: PlantMaterial((0.085, 0.153, 0.040), 0.82, transmission=0.23),
    RAY: PlantMaterial((0.75, 0.73, 0.65), 0.68, transmission=0.31, backface=(0.41, 0.30, 0.43)),
    RING: PlantMaterial((0.16, 0.064, 0.13), 0.68, transmission=0.21),
    DISC: PlantMaterial((0.56, 0.39, 0.080), 0.78),
}


@cache
def template(variant, detailed):
    rng = np.random.default_rng(42927 + variant)
    foliage, bloom = MeshBuffers(), MeshBuffers()
    for shoot in range(3 + variant % 2):
        height = rng.uniform(0.14, 0.34)
        bend = rng.uniform(0.04, 0.26)
        tilt = Rotation.from_euler("ZX", (shoot * 2.39996, rng.uniform(1.23, 1.53)))
        axis = axis_mesh(height, bend, 0.0018, 0.0009, 3 if detailed else 2, 4)
        foliage.add(LEAF, tilt.apply(axis["vertices"]), axis["faces"])
        leaves = np.linspace(0.13, 0.66, 5 if detailed else 3)
        locations = tilt.apply(arc_frame(height, bend, 0, leaves)[0])
        for index, (at, location) in enumerate(zip(leaves, locations, strict=True)):
            width = 0.014 * (1 - 0.58 * at)
            leaf = Blade(
                length=0.063 * (1 - 0.71 * at), width=width, widest=0.66,
                lobes=3, lobe_depth=0.075, bend=0.27, fold=0.16, petiole=0,
            ).mesh(4 if detailed else 2)
            direction = Rotation.from_euler("ZX", (index * 2.39996 + shoot, 0.40))
            foliage.add(LEAF, direction.apply(leaf["vertices"]) + location, leaf["faces"])
        top = tilt.apply(arc_frame(height, bend, 0, 1)[0])
        phase = rng.uniform(0, 2 * np.pi)
        ray_count = int(rng.integers(13, 19))
        width = rng.uniform(0.0039, 0.0051)
        size = rng.uniform(0.019, 0.026)
        points, faces = radial_rays(
            ray_count if detailed else 9, 0.0057, size, width, 0.003, phase,
            detailed=detailed,
        )
        petals = Rotation.from_euler("XY", rng.uniform(-0.22, 0.22, 2)).apply(points) + top
        bloom.add(RING, petals, faces[:, :2].reshape(-1, 3))
        bloom.add(RAY, petals, faces[:, 2:].reshape(-1, 3))
        disc, triangles = flower_disc(0.0063, 0.0036, phase)
        bloom.add(DISC, disc + top, triangles)
    return foliage, bloom
