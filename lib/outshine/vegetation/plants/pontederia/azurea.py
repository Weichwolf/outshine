"""Rooted camalote with a creeping submerged axis and raised round leaves."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.tube_topology import close_rings

TAXON_ID = "outshine:taxon:wcvp:259444"
LEAF = "camalote blade"
YOUNG_LEAF = "camalote young blade"
PETIOLE = "camalote petiole"
STEM = "camalote submerged stem"
SUBMERGED_LEAF = "camalote submerged blade"
MATERIALS = {
    LEAF: PlantMaterial((0.082, 0.204, 0.033), 0.44, transmission=0.29, smooth=True),
    YOUNG_LEAF: PlantMaterial(
        (0.128, 0.265, 0.049), 0.46, transmission=0.34, smooth=True
    ),
    PETIOLE: PlantMaterial((0.134, 0.226, 0.039), 0.55, transmission=0.18, smooth=True),
    STEM: PlantMaterial((0.088, 0.131, 0.039), 0.68, smooth=True),
    SUBMERGED_LEAF: PlantMaterial(
        (0.066, 0.145, 0.032), 0.60, transmission=0.22, smooth=True
    ),
}


@cache
def leaves():
    round_blade = Blade(
        length=1,
        width=1,
        widest=0.49,
        lobes=0,
        base_fill=0.16,
        bend=-0.42,
        fold=0.18,
        twist=0.12,
        petiole=0,
    )
    aerial = round_blade.mesh(8)
    t, s = aerial["parameters"].T
    ellipse_width = np.sqrt(t * (1 - t))
    width, _ = round_blade.width_profile(t)
    # Broaden the shoulders of the shared cupped sheet around an oval margin.
    aerial["vertices"][:, 0] += s * (ellipse_width - width) * (t > 0)
    aquatic = Blade(
        length=1,
        width=0.095,
        widest=0.48,
        lobes=0,
        base_fill=0.42,
        bend=0.31,
        fold=0.14,
        twist=0.15,
        petiole=0,
    ).mesh(4)
    return aerial, aquatic


def stem(
    meshes,
    material,
    centres,
    across,
    start_radius,
    end_radius,
    *,
    start_tangent=None,
    end_tangent=None,
):
    tangent = np.gradient(centres, axis=0)
    if start_tangent is not None:
        tangent[0] = start_tangent
    if end_tangent is not None:
        tangent[-1] = end_tangent
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    up = np.cross(across, tangent)
    angle = np.arange(5) * (2 * np.pi / 5)
    normals = (
        np.cos(angle)[None, :, None] * across
        + np.sin(angle)[None, :, None] * up[:, None, :]
    )
    radius = np.linspace(start_radius, end_radius, len(centres))
    points = centres[:, None, :] + radius[:, None, None] * normals
    mesh = close_rings(points, normals, centres, tangent)
    # These are connected axes. The exposed end-to-end joins use open rings.
    meshes.add(material, points.reshape(-1, 3), mesh["faces"][:-10])


def shoot(above, below, root, bed, depth, size, direction, clearance):
    reach = 0.31 + 0.20 * size
    if clearance <= reach + 0.25:
        return
    level = bed + depth
    cross = np.array([-direction[1], direction[0]])
    lower = np.array([0.0, 0.12, 0.31, 0.58, 1.0])
    stem_depth = min(0.075, 0.32 * depth)
    leader = np.column_stack(
        (
            root + reach * lower[:, None] * direction,
            bed + (depth - stem_depth) * np.sin(lower * np.pi / 2),
        )
    )
    stem(below, STEM, leader, [*cross, 0.0], 0.0043, 0.0034)

    aerial, aquatic = leaves()
    for i in (2, 3, 4):
        turn = -1 if i % 2 else 1
        wing = 0.61 * direction + turn * 0.7924 * cross
        wing /= np.linalg.norm(wing)
        lateral = np.array([wing[1], -wing[0], 0.0])
        node = leader[i]
        sub_axis = np.array([*wing, 0.0])
        sub_frame = np.stack((lateral, sub_axis, np.cross(lateral, sub_axis)))
        below.add(
            SUBMERGED_LEAF,
            aquatic["vertices"] @ sub_frame * (0.053 + 0.049 * size) + node,
            aquatic["faces"],
        )

        # The last two stem nodes carry the raised laminae; the earlier leaf is sessile.
        if i < 3:
            continue
        offset = 0.055 + (i - 3) * 0.021 + 0.048 * size
        height = 0.067 + (i - 3) * 0.066 + 0.068 * size
        collar = np.r_[node[:2] + 0.36 * offset * wing, level]
        tip = np.r_[node[:2] + offset * wing, level + height]
        middle = 0.5 * (collar + tip) + [0, 0, 0.014]
        crossing = tip - node
        stem(
            below,
            PETIOLE,
            np.vstack((node, collar)),
            lateral,
            0.0027,
            0.0023,
            end_tangent=crossing,
        )
        stem(
            above,
            PETIOLE,
            np.stack((collar, middle, tip)),
            lateral,
            0.0023,
            0.0013,
            start_tangent=crossing,
        )

        pitch = -0.16 + (i - 3) * 0.31 + 0.26 * size
        axis = np.r_[np.cos(pitch) * wing, np.sin(pitch)]
        normal = np.cross(lateral, axis)
        roll = turn * (0.35 * size - 0.09)
        lateral = np.cos(roll) * lateral + np.sin(roll) * normal
        frame = np.stack((lateral, axis, np.cross(lateral, axis)))
        width = 0.070 + 0.064 * size
        length = 0.086 + 0.057 * size
        lamina = (aerial["vertices"] * [width, length, length]) @ frame + tip
        material = YOUNG_LEAF if i == 3 and size < 0.42 else LEAF
        above.add(material, lamina, aerial["faces"])
