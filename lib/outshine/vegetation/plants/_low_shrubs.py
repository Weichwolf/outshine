"""Mesh assembly for low shrubs with simple or compound leaves."""

import numpy as np

from outshine.vegetation.woodland_shrubs import shrub_mesh


def coarse_blade(blade):
    side = np.array([0, -1, 0, 1])
    vertices, *_ = blade.evaluate([0, 0.55, 1, 0.55], side, np.where(side < 0, -1, 1))
    return {"vertices": vertices, "faces": np.array(((0, 3, 1), (3, 2, 1)))}


def trifoliate(leaf):
    points = [leaf["vertices"] + [0, 0.005, 0]]
    for angle in (-0.95, 0.95):
        c, s = np.cos(angle), np.sin(angle)
        rotation = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
        points.append(0.63 * leaf["vertices"] @ rotation)
    return {
        "vertices": np.concatenate(points),
        "faces": np.concatenate([leaf["faces"] + i * len(points[0]) for i in range(3)]),
    }


def shrub_product(plan, foliage, detailed, *, compound=False, leaf_group=0):
    segments = 3 if detailed else 2
    blade = plan.blades[0]
    leaf = blade.mesh(segments) if detailed else coarse_blade(blade)
    mesh, radius = shrub_mesh(
        plan,
        "dune shrub wood",
        foliage,
        segments,
        leaf_mesh=trifoliate(leaf) if compound else leaf,
        leaf_group=leaf_group if not detailed else 0,
    )
    return {
        name: (vertices.astype(np.float32), faces.astype(np.int32))
        for name, (vertices, faces) in mesh.items()
    }, radius
