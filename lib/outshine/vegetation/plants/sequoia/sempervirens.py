"""Tapered boles and layered crowns of Sequoia sempervirens."""

from functools import cache

import numpy as np
from scipy.ndimage import map_coordinates

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tube_topology import close_rings

REDWOOD_TAXON = "outshine:taxon:wcvp:378988"


REDWOOD_PROFILE = "coast redwood"


REDWOOD_BARK = "redwood bark"


REDWOOD_FOLIAGE = "redwood foliage"


HEIGHT = np.array((40.0, 57.0, 77.0, 92.0))


RADIUS = np.array((0.78, 1.34, 1.94, 2.60))


CROWN_BASE = (0.34, 0.41, 0.45, 0.50)


CROWN_REACH = (4.1, 6.0, 8.4, 10.2)


MAX_RADIUS_MULTIPLIER = 2.10


def _bake_bark(noise, fine, grain, patches):
    y, x = np.indices(fine.shape, dtype=np.float32)
    channels = noise((52, 3.2))
    offsets = 6.4 * noise((41, 13))
    fibres = map_coordinates(channels, [y, x + offsets], order=1, mode="grid-wrap")
    ridges = np.tanh(0.86 * fibres + 0.32 * noise((16, 6)))
    furrows = np.clip(-ridges - 0.19, 0, 1)
    tint = 0.91 + 0.20 * ridges - 0.22 * furrows + 0.06 * grain
    roughness = 0.89 + 0.045 * fibres + 0.023 * fine
    height = 0.026 * ridges - 0.025 * furrows + 0.0018 * fine
    macro = 0.50 + 0.13 * noise((39, 15))
    return tint, roughness, height, macro


MATERIALS = {
    REDWOOD_BARK: PlantMaterial(
        (0.172, 0.084, 0.046), 0.88,
        detail=REDWOOD_BARK,
        detail_scale=(2.42, 14.8, 0.088),
        bake_detail=_bake_bark,
    ),
    REDWOOD_FOLIAGE: PlantMaterial((0.046, 0.112, 0.039), 0.77, transmission=0.18),
}


def trunk_centre(form, t):
    t = np.asarray(t)
    east = HEIGHT[form] * 0.013 * t**2 * np.sin(form + 3.4 * t)
    north = HEIGHT[form] * 0.018 * t**2 * np.cos(form + 2.1 * t)
    return np.stack((east, north, HEIGHT[form] * t), axis=-1)


@cache
def redwood_stem(form, detailed):
    radius = RADIUS[form]
    t = np.unique(
        np.r_[
            0,
            0.005,
            0.011,
            0.019,
            0.030,
            0.048,
            0.073,
            np.linspace(0.10, 1, 29 if detailed else 10),
        ]
    )
    angle = -np.linspace(0, 2 * np.pi, 48 if detailed else 12, endpoint=False)
    radial = np.column_stack((np.cos(angle), np.sin(angle), np.zeros(len(angle))))
    centre = trunk_centre(form, t)
    girth = np.interp(
        t,
        (0, 0.022, 0.085, 0.28, 0.56, 0.83, 1),
        (1.28, 1.02, 0.91, 0.75, 0.52, 0.27, 0.016),
    )
    rng = np.random.default_rng(1177 + 17 * form)
    bearings = np.linspace(0, 2 * np.pi, 5, endpoint=False) + rng.uniform(
        -0.40, 0.40, 5
    )
    reach = rng.uniform(0.12, 0.71, 5)
    lobes = np.exp(13 * (np.cos(angle[:, None] - bearings) - 1)) @ reach
    flare = np.exp(-t * HEIGHT[form] / (1.35 * radius))
    flute = 0.047 * np.cos(5 * angle + form + t[:, None] * 2) + 0.030 * np.sin(
        8 * angle - t[:, None] * 5
    )
    section = radius * (girth[:, None] * (1 + flute) + flare[:, None] * lobes)
    surface = centre[:, None, :] + section[..., None] * radial
    along = np.gradient(surface, t, axis=0)
    around = np.roll(surface, -1, axis=1) - np.roll(surface, 1, axis=1)
    normals = np.cross(along, around)
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    tangent = np.gradient(centre, t, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    part = close_rings(surface, normals, centre, tangent)
    return part["vertices"], part["faces"]


def foliage_spray(origin, side, forward, length, width, lift):
    rise = np.array([0.0, 0.0, lift])
    vertices = origin + np.array(
        [
            -0.70 * length * forward,
            -0.22 * length * forward - width * side,
            0.42 * length * forward - 0.61 * width * side + 0.45 * rise,
            0.69 * length * forward + rise,
            0.28 * length * forward + 0.76 * width * side + 0.42 * rise,
            -0.30 * length * forward + 0.87 * width * side,
            0.47 * rise,
            -0.42 * rise,
        ]
    )
    edge = np.arange(6)
    faces = np.vstack(
        (
            np.c_[np.full(6, 6), (edge + 1) % 6, edge],
            np.c_[np.full(6, 7), edge, (edge + 1) % 6],
        )
    )
    return vertices, faces


@cache
def redwood_geometry(form, detailed, has_stem):
    meshes = MeshBuffers()
    if has_stem:
        meshes.add(REDWOOD_BARK, *redwood_stem(form, False))
    rng = np.random.default_rng(2063 + 23 * form)
    count = 27
    base = CROWN_BASE[form]
    fractions = np.linspace(base, 0.995, count) + rng.uniform(-0.016, 0.005, count)
    for index, t in enumerate(fractions):
        progress = (t - base) / (1 - base)
        spread = (0.58 + 0.64 * np.sin(np.pi * np.clip(progress, 0, 1)) ** 0.8) * (
            1.04 - 0.83 * progress**2
        )
        length = CROWN_REACH[form] * spread * rng.uniform(0.66, 1.22)
        heading = 2.39996 * index + rng.uniform(-0.56, 0.56)
        forward = np.array([np.cos(heading), np.sin(heading), 0.0])
        side = np.array([forward[1], -forward[0], 0.0])
        frame = np.column_stack((side, forward, (0, 0, 1)))
        start = trunk_centre(form, t)
        bend = rng.uniform(0.15, 0.74)
        branch_r = RADIUS[form] * (0.20 - 0.14 * progress) * rng.uniform(0.62, 1.1)
        if detailed:
            branch = axis_mesh(length, bend, branch_r, branch_r * 0.12, 6, 7)
            meshes.add(
                REDWOOD_BARK, branch["vertices"] @ frame.T + start, branch["faces"]
            )
        samples = np.linspace(0.33, 0.99, 10)
        centres = arc_frame(length, bend, 0, samples)[0] @ frame.T + start
        for spray, (sample, centre) in enumerate(zip(samples, centres, strict=True)):
            size = length * rng.uniform(0.16, 0.31) * (1.19 - 0.46 * sample)
            flip = rng.choice((-1, 1))
            lateral = flip * size * rng.uniform(0.4, 0.98)
            if not detailed and spray % 2:
                continue
            offset = centre + lateral * side
            size *= 1.0 if detailed else 1.17
            meshes.add(
                REDWOOD_FOLIAGE,
                *foliage_spray(offset, side, forward, size, 0.72 * size, 0.43 * size),
            )
    return meshes
