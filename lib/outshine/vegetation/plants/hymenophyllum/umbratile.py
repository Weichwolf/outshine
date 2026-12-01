"""Hanging, narrowly divided fronds of the Chilean epiphytic filmy fern."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade

TAXON_ID = "outshine:taxon:wcvp:3143287"
LAMINA = "Hymenophyllum umbratile frond"
VARIANTS = 8
VALDIVIAN_TEMPERATE_FORESTS = 563
SEGMENT_OUTLINE = np.array(
    [
        (0, 0, 0),
        (0.40, 0.31, 0.02),
        (0.50, 0.73, 0.09),
        (0.29, 0.94, 0.15),
        (0, 1, 0.18),
        (-0.29, 0.94, 0.15),
        (-0.50, 0.73, 0.09),
        (-0.40, 0.31, 0.02),
    ]
)
SEGMENT_FACES = np.column_stack(
    (np.zeros(6, dtype=int), np.arange(1, 7), np.arange(2, 8))
)

MATERIALS = {
    LAMINA: PlantMaterial((0.055, 0.198, 0.035), 0.63, transmission=0.42),
}


def habitat(cover, position, elevation):
    if not 25 <= elevation <= 940 or TAXON_ID not in cover.atlas.species.records:
        return False
    xy = position[None, :]
    land, province = cover.land_cells(xy, include_wood=True)
    if land[0] != 10 or province[0] != VALDIVIAN_TEMPERATE_FORESTS:
        return False
    lon, lat = cover.coordinates(xy)
    return bool(cover.atlas.native_mask(lat, lon, TAXON_ID)[0])


def orient(heading):
    sin, cos = np.sin(heading), np.cos(heading)
    return np.array([[cos, -sin, 0], [sin, cos, 0], [0, 0, 1]])


@cache
def frond(variant):
    """Open lamina with a narrow winged rachis and lobed, forward pinnae."""
    rng = np.random.default_rng(0xF120 + variant)
    petiole = rng.uniform(0.015, 0.025)
    length = rng.uniform(0.040, 0.090)
    width = rng.uniform(0.010, 0.025)
    mesh = MeshBuffers()
    stem = Blade(
        length=length,
        width=0.0011,
        base_fill=0.64,
        lobes=0,
        bend=0,
        fold=0,
        twist=0,
        petiole=petiole,
    ).mesh(7)
    mesh.add(LAMINA, stem["vertices"], stem["faces"])
    for fraction in np.linspace(0.065, 0.93, rng.integers(10, 15)):
        profile = np.sin(np.pi * fraction) ** 0.56
        for side in (-1, 1):
            tilt = side * (0.99 + 0.36 * profile + rng.uniform(-0.08, 0.08))
            pinna_length = 0.56 * width * profile * rng.uniform(0.86, 1.10)
            segment_width = 0.00135 * (0.64 + 0.36 * profile)
            base = [0, length * (fraction + rng.uniform(-0.013, 0.013)), 0]
            frame = orient(tilt)
            terminal = SEGMENT_OUTLINE * [segment_width, pinna_length, segment_width]
            mesh.add(LAMINA, terminal @ frame + base, SEGMENT_FACES)
            # Short divisions fan toward the frond tip from one side of the costa.
            for at, reach, turn in (
                (0.17, 0.45, 1.18),
                (0.34, 0.53, 0.98),
                (0.52, 0.43, 0.77),
            ):
                segment = SEGMENT_OUTLINE * [
                    segment_width * 0.78,
                    reach * pinna_length,
                    segment_width,
                ]
                segment = segment @ orient(-side * turn) + [0, at * pinna_length, 0]
                mesh.add(LAMINA, segment @ frame + base, SEGMENT_FACES)
    vertices, faces = mesh[LAMINA]
    vertices = np.asarray(vertices) + [0, petiole, 0]
    vertices[:, 0] *= width / np.ptp(vertices[:, 0])
    return vertices, np.asarray(faces, dtype="i4")
