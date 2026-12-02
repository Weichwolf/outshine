"""Build twig and stem meshes for plants with photosynthetic shoots."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation import PlantPlan
from outshine.vegetation.axis_surface import axis_mesh


def stem_crown(seed, levels, bark, shoots, detailed):
    plan = PlantPlan(seed, levels, ())
    rows = plan.tables(sum(plan.axis_counts), 0)
    orders = (rows["axis_paths"] >= 0).sum(axis=1)
    wood_samples, shoot_samples = ((5, 6), (3, 4)) if detailed else ((3, 4), (2, 3))
    meshes = MeshBuffers()
    for origin, frame, length, bend, tip_bend, radii, order in zip(
        rows["axis_origins"],
        rows["axis_frames"],
        rows["axis_lengths"],
        rows["axis_bends"],
        rows.get("axis_tip_bends", rows["axis_bends"]),
        rows["axis_radii"],
        orders,
        strict=True,
    ):
        woody = order < 2
        segments, sides = wood_samples if woody else shoot_samples
        part = axis_mesh(length, bend, *radii, segments, sides, tip_bend=tip_bend)
        vertices = part["vertices"] @ frame.T + origin
        meshes.add(bark if woody else shoots, vertices, part["faces"])
    products = {
        name: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (vertices, faces) in meshes.items()
    }
    radius = max(
        np.linalg.norm(xyz[:, :2], axis=1).max() for xyz, _ in products.values()
    )
    return products, float(radius)
