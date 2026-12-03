"""Low branching, ribbed stems of the Atlantic coastal cactus."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.tube_topology import close_rings

TAXON_ID = "outshine:taxon:wcvp:2413414"
PROFILE = "pilosocereus-arrabidae-1"
SKIN = "pilosocereus arrabidae stems"
AREOLE = "pilosocereus arrabidae areoles"
SPINE = "pilosocereus arrabidae spines"

MATERIALS = {
    SKIN: PlantMaterial((0.096, 0.141, 0.041), 0.73, smooth=True),
    AREOLE: PlantMaterial((0.286, 0.229, 0.126), 0.91),
    SPINE: PlantMaterial((0.219, 0.172, 0.084), 0.82),
}


def areoles(meshes, edges, outward, tangent, rng):
    centres = edges[2:-4].reshape(-1, 3)
    if not len(centres):
        return
    radial = outward[2:-4].reshape(-1, 3)
    axes = np.broadcast_to(tangent[2:-4, None], edges[2:-4].shape).reshape(-1, 3)
    across = np.cross(axes, radial)
    centres += radial * rng.uniform(0.0005, 0.0014, (len(centres), 1))
    pad = np.stack((
        centres + 0.0019 * axes,
        centres + 0.0015 * across,
        centres - 0.0019 * axes,
        centres - 0.0015 * across,
    ), axis=1)
    pad_faces = 4 * np.arange(len(centres))[:, None, None] + [[0, 2, 1], [0, 3, 2]]
    meshes.add(AREOLE, pad.reshape(-1, 3), pad_faces.reshape(-1, 3))
    for side in (-1, 0, 1):
        length = rng.uniform(0.006, 0.011, (len(centres), 1)) if side else 0.020
        tip = centres + length * (radial + 0.66 * side * across + 0.19 * axes)
        width = 0.00046 * np.cross(radial, across + (0.45 * side) * axes)
        vertices = np.stack((centres - width, centres + width, tip), axis=1)
        meshes.add(SPINE, vertices.reshape(-1, 3), np.arange(vertices.size // 3).reshape(-1, 3))


def stem(meshes, root, bearing, rise, reach, width, ribs, phase, detailed, rng):
    # Include the same apical shoulder in both meshes.
    length = np.hypot(rise, reach)
    stations = max(5, int(length / (0.011 if detailed else 0.065)))
    t = np.unique(np.r_[np.linspace(0, 0.94, stations), 0.974, 0.993, 1.0])
    direction = np.array((np.cos(bearing), np.sin(bearing), 0))
    centres = root + (reach * (1 - (1 - t) ** 2.7))[:, None] * direction
    centres[:, 2] += rise * (0.48 * t + 0.52 * t**1.7)
    tangents = np.gradient(centres, axis=0)
    tangents /= np.linalg.norm(tangents, axis=1, keepdims=True)
    across = np.array((direction[1], -direction[0], 0))
    normal = np.cross(across, tangents)
    sides_per_rib = 4 if detailed else 2
    angle = 2 * np.pi * np.arange(ribs * sides_per_rib) / (ribs * sides_per_rib)
    theta = angle[None, :] + phase + 0.069 * np.sin(4 * t[:, None])
    outward = (
        np.cos(theta)[..., None] * across
        + np.sin(theta)[..., None] * normal[:, None, :]
    )
    rib = 0.143 * np.cos(angle * ribs) - 0.028 * np.cos(2 * angle * ribs)
    shoulder = np.clip((1 - t) / 0.058, 0.014, 1)
    taper = np.sqrt(shoulder * (2 - shoulder))
    girth = width * taper * np.interp(t, (0, 0.13, 0.53, 1), (0.86, 1, 0.98, 0.79))
    vertices = centres[:, None, :] + (girth[:, None] * (1 + rib))[..., None] * outward
    mesh = close_rings(vertices, outward, centres, tangents)
    meshes.add(SKIN, mesh["vertices"], mesh["faces"])
    if detailed:
        areoles(meshes, vertices[:, ::sides_per_rib].copy(), outward[:, ::sides_per_rib], tangents, rng)


@cache
def shrub(variant, detailed):
    shape = np.random.default_rng(2413414 + variant)
    details = np.random.default_rng(196663 + variant)
    meshes = MeshBuffers()
    rise = (0.77, 1.04, 1.32, 0.59)[variant] * shape.uniform(0.95, 1.05)
    bearing = shape.uniform(0, 2 * np.pi)
    width = 0.034 + rise * 0.014
    main_reach = shape.uniform(0.055, 0.155)
    root = np.array((0.0, 0.0, -0.025))
    stem(meshes, root, bearing, rise, main_reach, width, 5 + variant % 2,
         shape.uniform(0, 2 * np.pi), detailed, details)
    for branch in range((2, 3, 4, 2)[variant]):
        collar = 0 if branch < 2 else shape.uniform(0.17, 0.37)
        base = root + np.array((
            main_reach * (1 - (1 - collar) ** 2.7) * np.cos(bearing),
            main_reach * (1 - (1 - collar) ** 2.7) * np.sin(bearing),
            rise * (0.48 * collar + 0.52 * collar**1.7),
        ))
        stem(meshes, base, bearing + 2.4 * (branch + 1) + shape.uniform(-0.43, 0.43),
             rise * shape.uniform(0.30, 0.73), shape.uniform(0.14, 0.43),
             width * shape.uniform(0.59, 0.83), 5 + branch % 2,
             shape.uniform(0, 2 * np.pi), detailed, details)
    geometry = {
        name: (np.asarray(points, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (points, faces) in meshes.items()
    }
    return geometry, max(np.linalg.norm(v[:, :2], axis=1).max() for v, _ in geometry.values())
