"""Nodal shoots and decussate foliage of emergent Gomphrena elegans."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.triangle_clip import clip_triangles
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import tube_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.shoot_plan import Shoot, normal_frame

TAXON_ID = "outshine:taxon:wcvp:2829160"
STEM = "Gomphrena elegans nodal stem"
LEAF = "Gomphrena elegans leaf"
TIP = "Gomphrena elegans young leaf"
MATERIALS = {
    STEM: PlantMaterial((0.124, 0.140, 0.046), 0.72, smooth=True),
    LEAF: PlantMaterial((0.068, 0.189, 0.030), 0.67, transmission=0.26, smooth=True),
    TIP: PlantMaterial((0.110, 0.237, 0.047), 0.63, transmission=0.31, smooth=True),
}
VARIANTS = 12
UP = np.array((0, 0, 1))
UPRIGHT = np.array(((0, 1, 0), (0, 0, 1), (1, 0, 0)))


def append_axis(meshes, plan, orientation, origin, radius):
    placements = plan.detail(plan.count)
    nodes = placements["stem_parameter"][::2]
    t = np.linspace(0, 1, 23)
    knots = np.exp(-((t[:, None] - nodes) / 0.019) ** 2).sum(axis=1)
    radii = radius * (1 - 0.68 * t) * (1 + 0.22 * knots)
    stem = tube_mesh(plan.length, plan.bend, radii, np.gradient(radii, t), 5)
    meshes.add(STEM, stem["vertices"] @ orientation + origin, stem["faces"])
    mesh = plan.blade.mesh(5)
    for position, frame, t in zip(
        placements["origins"], placements["frames"], placements["stem_parameter"], strict=True,
    ):
        scale = 0.59 + 0.41 * np.sin(np.pi * t / 1.26)
        vertices = (scale * mesh["vertices"] @ frame.T + position) @ orientation + origin
        meshes.add(TIP if t > 0.82 else LEAF, vertices, mesh["faces"])
    return placements


@cache
def crown(variant):
    rng = np.random.default_rng(0x7083 + variant)
    blade = Blade(
        length=rng.uniform(0.050, 0.076), width=rng.uniform(0.018, 0.026),
        widest=0.49, lobes=0, base_fill=0.085, bend=-0.51,
        fold=0.20, twist=rng.uniform(-0.49, 0.49), petiole=0.009,
    )
    main = Shoot(
        seed=variant, length=rng.uniform(0.84, 1.18), bend=rng.uniform(0.54, 1.08),
        internode=rng.uniform(0.073, 0.103), first=0.30, last=0.96,
        arrangement="decussate", leaf_angle=rng.uniform(1.03, 1.30), blade=blade,
    )
    meshes = MeshBuffers()
    axis = append_axis(meshes, main, UPRIGHT, np.zeros(3), 0.0044)
    for branch, station in enumerate((0.39, 0.56, 0.71)):
        nodes = axis["stem_parameter"][branch % 2::2]
        node = 2 * np.argmin(np.abs(nodes - station)) + branch % 2
        origin = axis["nodes"][node] @ UPRIGHT
        outward = axis["frames"][node, :, 1] @ UPRIGHT
        direction = np.r_[outward[:2], rng.uniform(0.59, 0.92)]
        direction /= np.linalg.norm(direction)
        orientation = normal_frame(direction[None], UP)[0].T
        lateral = Shoot(
            seed=variant * 4 + branch + 1, length=rng.uniform(0.22, 0.38), bend=-0.22,
            internode=0.068, first=0.24, last=0.95, arrangement="decussate",
            leaf_angle=1.15, blade=blade,
        )
        append_axis(meshes, lateral, orientation, origin, 0.0024)

    geometry = {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in meshes.items()}
    vertices = np.concatenate([points for points, _ in geometry.values()])
    return geometry, np.linalg.norm(vertices[:, :2], axis=1).max(), vertices[:, 2].max()


def shoot(above, below, root, bed, depth, size, direction, clearance):
    geometry, radius, top = crown(min(int(size * VARIANTS), VARIANTS - 1))
    scale = 0.82 + 0.37 * size
    spread = min(scale, (clearance - 0.015) / radius)
    if spread < 0.58 * scale or scale * top - depth < 0.09:
        return
    rotation = np.array((direction, [-direction[1], direction[0]]))
    for material, (vertices, faces) in geometry.items():
        local = vertices * [spread, spread, scale]
        points = np.column_stack((root + local[:, :2] @ rotation, bed + local[:, 2]))
        distance = local[:, 2] - depth
        for meshes, sign in ((above, 1), (below, -1)):
            cut, triangles = clip_triangles(points, faces, sign * distance)
            if len(triangles):
                used, indices = np.unique(triangles, return_inverse=True)
                meshes.add(material, cut[used], indices.reshape(-1, 3))
