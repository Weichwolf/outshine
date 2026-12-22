"""Bounded unidentified graminoid tuft meshes from analytical folded blades."""

from dataclasses import replace

import numpy as np
from scipy.spatial.transform import Rotation

from .blade_surface import Blade, blade_mesh_batch

GRAMINOID_BLADE = Blade(
    length=0.45,
    width=0.009,
    widest=0.1,
    lobes=0,
    lobe_depth=0,
    base_fill=0.7,
    bend=1.15,
    fold=0.25,
    fold_power=1,
    twist=0,
    petiole=0,
)


def graminoid_tuft_mesh(
    seed,
    blades=12,
    segments=8,
    *,
    length_m=(0.25, 0.48),
    width_m=(0.006, 0.012),
    lean_rad=(0.08, 0.4),
    bend_rad=(0.6, 1.4),
):
    if (
        type(seed) is not int
        or not 0 <= seed < 2**64
        or type(blades) is not int
        or not 1 <= blades <= 64
    ):
        raise ValueError("uint64 seed and one to 64 authored tuft blades required")
    rng = np.random.Generator(np.random.PCG64(seed))
    recipes, frames, origins = [], [], []
    for _ in range(blades):
        blade = replace(
            GRAMINOID_BLADE,
            length=rng.uniform(*length_m),
            width=rng.uniform(*width_m),
            bend=rng.uniform(*bend_rad),
            twist=rng.uniform(-0.2, 0.2),
        )
        recipes.append(blade)
        # Uppercase intrinsic axes give world-Z azimuth after upright lean.
        frame = Rotation.from_euler(
            "ZX", (rng.uniform(0, 2 * np.pi), np.pi / 2 - rng.uniform(*lean_rad))
        ).as_matrix()
        angle, radius = rng.uniform(0, 2 * np.pi), 0.06 * np.sqrt(rng.random())
        origin = np.array((radius * np.cos(angle), radius * np.sin(angle), -0.008))
        frames.append(frame.T)
        origins.append(origin)
    mesh = blade_mesh_batch(recipes, segments)
    frames = np.asarray(frames)
    vertices = mesh["vertices"].reshape(blades, -1, 3) @ frames
    vertices += np.asarray(origins)[:, None, :]
    normals = mesh["normals"].reshape(blades, -1, 3) @ frames
    t, s = mesh["parameters"].T
    return {
        "vertices": vertices.reshape(-1, 3),
        "faces": mesh["faces"],
        "normals": normals.reshape(-1, 3),
        "uv": np.column_stack(((s + 1) / 2, t)),
        "blade_index": np.repeat(np.arange(blades, dtype=np.uint8), vertices.shape[1]),
    }
