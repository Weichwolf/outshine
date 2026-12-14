"""Ornamental grasses and trailing foliage rooted in a metre of cultivated soil."""

from functools import lru_cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_members import circular_sweep

from .blade_surface import Blade
from .graminoid import graminoid_tuft_mesh


def trough_plants(seed):
    pattern = seed % 16
    yield "grass blades", *_row(pattern)
    if pattern % 4:
        yield "foliage", *_trailers(pattern)


@lru_cache(maxsize=16)
def _row(pattern):
    points, faces = [], []
    for i, x in enumerate(np.linspace(-0.4, 0.4, 5)):
        tuft = graminoid_tuft_mesh(
            pattern * 5 + i,
            blades=16,
            segments=3,
            length_m=(0.22, 0.38 + 0.04 * (pattern % 4)),
            width_m=(0.015, 0.032),
            lean_rad=(0.03, 0.28),
            bend_rad=(0.45, 1.1),
        )
        vertices = tuft["vertices"]
        points.append(vertices + [x, 0, 0])
        faces.append(tuft["faces"] + i * len(vertices))
    return np.vstack(points), np.vstack(faces)


@lru_cache(maxsize=16)
def _trailers(pattern):
    """Root stems in the trough, arch across the handrail and drape outside."""
    rng = np.random.default_rng(pattern)
    mesh = MeshBuffers()
    blade = Blade(
        length=0.17,
        width=0.11,
        widest=0.4,
        lobes=0,
        bend=0.25,
        fold=0.32,
        petiole=0.018,
    ).mesh(4)
    for x in np.linspace(-0.42, 0.42, 7):
        reach = rng.uniform(0.23, 0.29)
        peak = rng.uniform(0.13, 0.22)
        fall = rng.uniform(0.27, 0.68)
        nodes = int(np.ceil((peak + fall) / 0.064))
        z = np.linspace(peak - 0.05, -fall, nodes)
        path = np.array([[x, 0.04, -0.015], [x, 0.06, peak * 0.7], [x, 0.15, peak]])
        stem = np.vstack(
            (
                path,
                np.column_stack((np.full(nodes, x), reach + 0.016 * np.sin(z * 12), z)),
            )
        )
        circular_sweep(mesh, stem, [1, 0, 0], 0.004, "foliage", sides=4)
        for i, point in enumerate(stem[2:]):
            tip = np.array(
                [
                    (-1) ** i * rng.uniform(0.55, 1.0),
                    0.5,
                    rng.uniform(-1.1, -0.3) if i else 0.6,
                ]
            )
            tip /= np.linalg.norm(tip)
            across = np.cross([0, 1, 0], tip)
            across /= np.linalg.norm(across)
            basis = np.stack((across, tip, np.cross(across, tip)))
            scale = rng.uniform(0.74, 1.1)
            mesh.add(
                "foliage", point + scale * (blade["vertices"] @ basis), blade["faces"]
            )
    mesh.pack()
    return mesh["foliage"]
