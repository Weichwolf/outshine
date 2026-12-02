"""Oceana serrulata with blunt ribbon blades and toothed distal margins."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.plants._seagrass import tapered_ribbon
from outshine.vegetation.shoot_plan import normal_frame

TAXON_ID = "outshine:taxon:wcvp:530646"
MATERIAL = "serrated ribbon seagrass"

MATERIALS = {
    MATERIAL: PlantMaterial((0.073, 0.156, 0.036), 0.63, transmission=0.32),
}


def blade(length, width, bend, roll, *, detailed):
    # Keep the strap broad until the blunt tip. Teeth are concentrated there.
    end = 1 - 0.5 * width / length
    if detailed:
        teeth = np.linspace(0.72, end, 11)
        along = np.r_[np.linspace(0, 0.65, 7), teeth, (1 + end) / 2, 1]
    else:
        along = np.array([0.0, 0.24, 0.48, 0.73, end, 1.0])
    cap = np.minimum((1 - along) / (1 - end), 1)
    half_width = 0.5 * width * np.sqrt(cap * (2 - cap))
    half_width *= np.interp(along, (0, 0.22, 0.65, 1), (0.63, 0.92, 1, 1))
    centre, _, lateral, normal = arc_frame(length, bend, roll, along)
    if not detailed:
        return tapered_ribbon(centre, half_width[:-1, None] * lateral[:-1])
    left, right = half_width.copy(), half_width.copy()
    start = len(along) - len(teeth) - 2
    left[start : start + len(teeth) : 2] *= 0.83
    right[start + 1 : start + len(teeth) : 2] *= 0.83
    edge = (0.16 * half_width)[:, None] * normal
    points = np.stack(
        (centre - left[:, None] * lateral + edge, centre,
         centre + right[:, None] * lateral + edge), axis=1,
    )
    strips = 3 * np.arange(len(along) - 2)[:, None, None]
    faces = strips + np.array([[0, 1, 3], [1, 4, 3], [1, 2, 4], [2, 5, 4]])
    cap_faces = 3 * (len(along) - 2) + np.array([[0, 1, 3], [1, 2, 3]])
    return points.reshape(-1, 3)[:-2], np.vstack((faces.reshape(-1, 3), cap_faces))


def shoot(rng, *, detailed=True):
    plant = MeshBuffers()
    azimuth = rng.uniform(0, 2 * np.pi)
    for index in range(rng.integers(3, 5)):
        angle = azimuth + np.pi * index + rng.uniform(-0.32, 0.32)
        radial = np.array([np.cos(angle), np.sin(angle), 0.0])
        inclination = 0.12 + 0.11 * index + rng.uniform(0.0, 0.11)
        direction = radial * np.sin(inclination) + [0, 0, np.cos(inclination)]
        frame = normal_frame(direction, [0, 0, -1])
        points, faces = blade(
            rng.uniform(0.072, 0.148), rng.uniform(0.0045, 0.0085),
            rng.uniform(0.38, 1.02), rng.uniform(-0.48, 0.48),
            detailed=detailed,
        )
        plant.add(MATERIAL, points @ frame.T + radial * 0.0012, faces)
    vertices, faces = plant[MATERIAL]
    return {MATERIAL: (np.asarray(vertices), np.asarray(faces))}
