"""An arching rosette of narrow, auriculate Western sword fern fronds."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame

TAXON_ID = "outshine:taxon:wcvp:3151340"
PROFILE = "western sword fern"
FROND = "redwood fern"
STIPE = "western sword fern stipe"
MATERIALS = {
    FROND: PlantMaterial(
        (0.072, 0.155, 0.031),
        0.56,
        transmission=0.28,
        backface=(0.119, 0.174, 0.051),
    ),
    STIPE: PlantMaterial((0.123, 0.104, 0.043), 0.70),
}


@cache
def pinna(detailed):
    s = np.array(
        (0, 0.055, 0.115, 0.19, 0.27, 0.36, 0.46, 0.56, 0.66, 0.76, 0.86, 0.94, 1)
    )
    if not detailed:
        s = s[[0, 3, 8, -1]]
    width = 0.42 * np.sin(np.pi * s**0.68) ** 0.77 + 0.015
    toward_tip = width + 0.47 * np.exp(-(((s - 0.115) / 0.09) ** 2))
    if detailed:
        teeth = np.where(np.arange(len(s)) % 2 == 0, 0.10 * width, -0.13 * width)
        toward_tip += teeth
        width -= teeth
        across = np.column_stack((-width, np.zeros(len(s)), toward_tip))
        fold = np.array((-0.018, 0, -0.014))
    else:
        across = np.column_stack((-width, toward_tip))
        fold = np.array((-0.018, -0.014))
    camber = -0.058 * s[:, None] ** 2 + np.sin(np.pi * s[:, None]) * fold
    vertices = np.stack(
        (across, np.broadcast_to(s[:, None], across.shape), camber), axis=-1
    )
    stride = across.shape[1]
    a = np.arange((len(s) - 1) * stride).reshape(-1, stride)[:, :-1].ravel()
    faces = np.stack((a, a + 1, a + stride, a + 1, a + stride + 1, a + stride), axis=1)
    return vertices.reshape(-1, 3), faces.reshape(-1, 3)


def frond(length, bend, rng, detailed):
    first = rng.uniform(0.19, 0.24)
    pairs = int(np.clip(length * 40, 27, 48)) if detailed else 11
    s = np.linspace(first, 0.954, 2 * pairs)
    sides = np.tile((-1, 1), pairs)
    taper = np.interp(
        (s - first) / (0.954 - first),
        (0, 0.12, 0.47, 0.78, 1),
        (0.67, 1, 0.79, 0.47, 0.13),
    )
    spans = np.minimum(0.139, 0.112 * length * taper * rng.uniform(0.91, 1.09, len(s)))
    widths = 0.105 * spans * (1 if detailed else 3.15)
    angle = 1.30 - 0.45 * (s - first) / (0.954 - first)
    s = np.r_[s, 0.957]
    spans = np.r_[spans, 0.043 * length]
    widths = np.r_[widths, 0.004]
    angle = np.r_[angle, 0.0]
    sides = np.r_[sides, -1]
    centre, tangent, lateral, normal = arc_frame(length, bend, 0.075, s)
    sine, cosine = np.sin(angle)[:, None], np.cos(angle)[:, None]
    heading = cosine * tangent + (sides[:, None] * sine) * lateral
    acroscopic = sine * tangent - (sides[:, None] * cosine) * lateral
    axes = np.stack((acroscopic, heading, normal), axis=2)
    points, faces = pinna(detailed)
    scales = np.column_stack((widths, spans, spans))
    vertices = np.einsum("nki,nji->nkj", points[None] * scales[:, None, :], axes)
    vertices += centre[:, None, :]
    indices = faces[None] + np.arange(len(s))[:, None, None] * len(points)
    indices[sides == 1] = indices[sides == 1, :, ::-1].copy()
    return vertices.reshape(-1, 3), indices.reshape(-1, 3)


@cache
def geometry(variant, detailed):
    rng = np.random.default_rng(0xB7DA + variant)
    meshes = MeshBuffers()
    for i in range(15 + 2 * variant):
        outer = rng.random()
        length = rng.uniform(0.72, 1.07) * (0.88 + 0.065 * variant + 0.26 * outer)
        bend = -0.82 - 0.60 * outer + rng.uniform(-0.09, 0.09)
        lean = 1.39 - 0.59 * outer + rng.uniform(-0.08, 0.08)
        heading = 2.39996 * i + rng.uniform(-0.22, 0.22)
        rotation = Rotation.from_euler("ZX", (heading, lean))
        origin = 0.019 * np.array((np.cos(heading), np.sin(heading), 0))
        stalk = axis_mesh(length, bend, 0.0025, 0.00040, 11 if detailed else 6, 4)
        pinna_rng = np.random.default_rng(0x1DA7 + 64 * variant + i)
        points, faces = frond(length, bend, pinna_rng, detailed)
        meshes.add(FROND, rotation.apply(points) + origin, faces)
        meshes.add(STIPE, rotation.apply(stalk["vertices"]) + origin, stalk["faces"])
    parts = {
        name: (np.asarray(points, dtype=np.float32), np.asarray(faces, dtype=np.int32))
        for name, (points, faces) in meshes.items()
    }
    radius = max(
        np.linalg.norm(points[:, :2], axis=1).max() for points, _ in parts.values()
    )
    return parts, float(radius)
