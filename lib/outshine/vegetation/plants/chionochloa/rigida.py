"""Dense Chionochloa rigida crowns with sweeping blades and dry outer sheaths."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial

TAXON_ID = "outshine:taxon:wcvp:404648"
NOMINATE_TAXON_ID = "outshine:taxon:wcvp:477082"
PROFILE = "chionochloa-rigida-1"
GREEN = "chionochloa rigida live blades"
STRAW = "chionochloa rigida cured blades"
SHEATH = "chionochloa rigida dry sheaths"
MATERIALS = {
    GREEN: PlantMaterial((0.122, 0.163, 0.041), 0.71, transmission=0.22, smooth=True),
    STRAW: PlantMaterial((0.365, 0.245, 0.088), 0.76, transmission=0.18, smooth=True),
    SHEATH: PlantMaterial((0.237, 0.144, 0.044), 0.85, transmission=0.07),
}


def curved_blade(base, angle, length, width, lean, bend, segments):
    t = np.linspace(0, 1, segments + 1)
    tangent = lean + bend * t
    forward = np.array([np.cos(angle), np.sin(angle), 0.0])
    side = np.array([-forward[1], forward[0], 0])
    distance = length / bend
    reach = distance * (np.cos(lean) - np.cos(tangent))
    rise = distance * (np.sin(tangent) - np.sin(lean))
    axis = base + reach[:, None] * forward + rise[:, None] * (0, 0, 1)
    radius = width / 2 * np.maximum(1 - t, 0.007) ** 0.75
    ridge = axis + (0.23 * radius)[:, None] * (
        np.cos(tangent)[:, None] * forward - np.sin(tangent)[:, None] * (0, 0, 1)
    )
    vertices = np.stack(
        (axis - radius[:, None] * side, ridge, axis + radius[:, None] * side), axis=1
    )
    faces = np.arange(segments)[:, None] * 3 + [0, 3, 1, 1, 3, 4, 1, 4, 2, 2, 4, 5]
    return vertices.reshape(-1, 3), faces.reshape(-1, 3)


@cache
def crown(variant, detail, cured):
    rng = np.random.default_rng(404648 + variant)
    meshes = MeshBuffers()
    counts = (14, 31, 74)
    segments = (2, 3, 6)
    direction = rng.uniform(0, 2 * np.pi)
    for index in range(74):
        angle = direction + index * 2.39996 + rng.uniform(-0.25, 0.25)
        outer = rng.uniform(0, 1)
        skirt = rng.random() < 0.22
        length = rng.uniform(0.32, 0.77) * (0.73 if skirt else 1.0)
        lean = (0.33 if skirt else 0.035) + outer * 0.42
        bend = rng.uniform(1.46, 2.31) if skirt else 0.34 + 1.82 * outer
        radius = rng.uniform(0.026, 0.124) * (0.38 + 0.62 * outer)
        base = radius * np.array((np.cos(angle), np.sin(angle), 0))
        width = rng.uniform(0.0038, 0.0070)
        dry = rng.random() < (0.58 if cured else 0.22) + 0.28 * outer
        if index >= counts[detail]:
            continue
        material = SHEATH if skirt else STRAW if dry else GREEN
        # Coarser ribbons represent several overlapping blades.
        width *= (2.7, 1.62, 1.0)[detail]
        meshes.add(
            material,
            *curved_blade(base, angle, length, width, lean, bend, segments[detail]),
        )
    return {
        name: (np.asarray(points, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (points, faces) in meshes.items()
    }
