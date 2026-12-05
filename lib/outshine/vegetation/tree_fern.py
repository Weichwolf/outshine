"""Mount compound pinnae on the curved axes of tree-fern fronds."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame


def mount_pinnae(
    meshes, material, rng, origin, rotation, length, bend, template, *,
    pairs=14, stipe_m=0.45, max_span_m=0.47, span_fraction=0.185,
):
    stipe = stipe_m / length
    t = np.repeat(np.linspace(stipe + 0.02, 0.968, pairs), 2)
    side = np.tile((-1, 1), pairs)
    t += np.where(side < 0, -0.005, 0.005) + rng.uniform(-0.009, 0.009, len(t))
    s = (t - stipe) / (1 - stipe)
    span = np.interp(s, [0, 0.19, 0.49, 0.79, 1], [0.72, 1, 0.79, 0.49, 0.09])
    span *= min(max_span_m, span_fraction * length) * rng.uniform(0.94, 1.06, len(t))
    twist = rng.uniform(-0.50, 0.50)
    centre, tangent, lateral, normal = arc_frame(length, bend, twist, t)
    angle = side * (np.deg2rad(78) - 0.54 * s)
    forward = np.sin(angle)[:, None] * lateral + np.cos(angle)[:, None] * tangent
    across = np.cos(angle)[:, None] * lateral - np.sin(angle)[:, None] * tangent
    frames = np.stack((across, forward, normal), axis=-1)
    vertices, faces = template
    mounted = np.einsum("mj,nij->nmi", vertices, frames) * span[:, None, None]
    mounted += centre[:, None, :]
    offsets = np.arange(len(span), dtype=np.int32) * len(vertices)
    meshes.add(
        material,
        rotation.apply(mounted.reshape(-1, 3)) + origin,
        (faces + offsets[:, None, None]).reshape(-1, 3),
    )


@cache
def compound_pinna(detailed):
    if not detailed:
        blade = Blade(
            length=1,
            width=0.33,
            widest=0.30,
            lobes=5,
            lobe_depth=0.41,
            base_fill=0.30,
            bend=-0.57,
            fold=0.20,
            petiole=0,
        ).mesh(8)
        return blade["vertices"], blade["faces"]

    meshes = MeshBuffers()
    midrib = axis_mesh(1, -0.57, 0.006, 0.0015, 9, 4)
    meshes.add("pinna", midrib["vertices"], midrib["faces"])
    pinnule = Blade(
        length=1,
        width=0.37,
        widest=0.33,
        lobes=3,
        lobe_depth=0.30,
        base_fill=0.44,
        bend=-0.16,
        fold=0.26,
        petiole=0,
    ).mesh(6)
    for index, t in enumerate(np.linspace(0.035, 0.92, 19)):
        centre, tangent, lateral, normal = arc_frame(1, -0.57, 0, t)
        frame = np.stack((lateral, tangent, normal), axis=-1)
        side = (-1) ** index
        angle = side * (1.29 - 0.42 * t)
        reach = np.interp(t, [0, 0.18, 0.58, 1], [0.16, 0.24, 0.20, 0.045])
        vertices = pinnule["vertices"] * reach
        points = Rotation.from_euler("Z", angle).apply(vertices)
        meshes.add("pinna", points @ frame.T + centre, pinnule["faces"])
    tip = Blade(length=0.19, width=0.049, bend=-0.18, petiole=0).mesh(6)
    centre, tangent, lateral, normal = arc_frame(1, -0.57, 0, 0.82)
    frame = np.stack((lateral, tangent, normal), axis=-1)
    meshes.add("pinna", tip["vertices"] @ frame.T + centre, tip["faces"])
    return tuple(map(np.asarray, meshes["pinna"]))
