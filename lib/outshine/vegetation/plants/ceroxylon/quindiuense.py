"""The white stipe and pendulous crown of Ceroxylon quindiuense."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.vegetation.plants._pinnate_palm import pinnate_frond
from outshine.vegetation.tube_topology import close_rings
from outshine.world.mesh import Meshes

TAXON_ID = "outshine:taxon:wcvp:37270"
PROFILE = "quindio-wax-palm-1"
STIPE = "wax palm stipe"
SCARS = "wax palm leaf scars"
RACHIS = "wax palm rachis"
PINNAE = "wax palm pinnae"
HEIGHTS = (21.4, 29.5, 37.6, 44.4)
RADII_M = (0.137, 0.170, 0.177, 0.186)


def stipe_mesh(meshes, height, radius, lean, wave, detailed, rng):
    scars = np.cumsum(rng.uniform(0.12, 0.28, int(height / 0.11)))
    scars = scars[(scars > 0.27) & (scars < height - 0.09)]
    if not detailed:
        scars = scars[::4]
    rings = np.unique(np.r_[0.0, 0.035, 0.10, scars, scars + 0.025, height])
    t = rings / height
    shoulder = 0.22 * np.sin(np.pi * t) ** 2
    taper = 1.0 - 0.27 * t**1.17 + 0.28 * np.exp(-rings / 0.34)
    bark_mark = 0.05 * np.isin(rings, scars)
    size = radius * (taper + shoulder + bark_mark)
    xy = t[:, None] ** 1.35 * lean + np.sin(2 * np.pi * t[:, None]) * wave
    axis = np.column_stack((xy, rings - 0.07))
    sides = 14 if detailed else 8
    angle = np.arange(sides) * (2 * np.pi / sides)
    radial = np.column_stack((np.cos(angle), -np.sin(angle), np.zeros(sides)))
    rib = 1 + 0.037 * np.cos(3 * angle - 4 * t[:, None])
    surface = axis[:, None] + (size[:, None] * rib)[..., None] * radial
    surface[..., 2] += (0.011 * np.sin(angle))[None] * np.sin(np.pi * t**0.14)[:, None]
    along = np.gradient(surface, rings, axis=0)
    around = np.roll(surface, -1, axis=1) - np.roll(surface, 1, axis=1)
    normals = np.cross(along, around)
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    tube = close_rings(surface, normals, axis, np.broadcast_to((0, 0, 1), axis.shape))
    faces = tube["faces"]
    band = np.isin(rings[:-1], scars)
    mask = np.r_[np.repeat(band, 2 * sides), np.zeros(2 * sides, dtype=bool)]
    for material, keep in ((STIPE, ~mask), (SCARS, mask)):
        used, indices = np.unique(faces[keep], return_inverse=True)
        meshes.add(material, tube["vertices"][used], indices.reshape(-1, 3))
    return axis[-1]


@cache
def wax_palm(variant, detailed):
    height, radius = HEIGHTS[variant], RADII_M[variant]
    rng = np.random.default_rng([0xCE20, variant])
    lean = rng.uniform(-0.035, 0.035, 2) * height
    wave = rng.uniform(-0.012, 0.012, 2) * height
    count = (15, 17, 19, 17)[variant]
    ages = np.linspace(0, 1, count)
    headings = np.arange(count) * 2.39996 + rng.uniform(-0.24, 0.24, count)
    tilts = 1.05 * (1 - ages**0.67) + rng.uniform(-0.11, 0.17, count)
    length = (0.63 + 0.37 * np.sin(2.2 * ages)) * rng.uniform(3.6, 5.15, count)
    bend = -rng.uniform(0.84, 1.66, count)
    petiole = rng.uniform(0.48, 0.79, count)
    pinnae = rng.integers(84, 115, count)
    reaches = rng.uniform(0.89, 1.45, count)
    meshes = Meshes()
    stem = stipe_mesh(
        meshes,
        height,
        radius,
        lean,
        wave,
        detailed,
        np.random.default_rng([0x142B, variant]),
    )
    for index, heading in enumerate(headings):
        rotation = Rotation.from_euler("ZX", (heading, tilts[index]))
        origin = stem + (
            radius * -np.sin(heading),
            radius * np.cos(heading),
            -0.47 * ages[index],
        )
        pinnate_frond(
            meshes,
            origin,
            rotation,
            rng,
            length=length[index],
            bend=bend[index],
            petiole=petiole[index],
            pinnae=int(pinnae[index]),
            width=0.047,
            reach=reaches[index],
            droop=1.27,
            detailed=detailed,
            rachis=RACHIS,
            foliage=PINNAE,
        )
    products = {
        material: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for material, (vertices, faces) in meshes.items()
    }
    reach = max(
        np.linalg.norm(vertices[:, :2], axis=1).max()
        for vertices, _ in products.values()
    )
    return products, reach
