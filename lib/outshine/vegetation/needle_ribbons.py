"""Two-ranked flattened needles on canonical conifer shoots."""

import numpy as np

from outshine.vegetation.curve_frame import arc_frame


def needle_ribbons(wood, path, pattern, stride, lengths, widths, *, blunt_tip):
    axis = wood.axis(path)
    count = pattern.count(axis.length)
    station = np.arange(count)
    keep = (station // 2 + axis.id) % stride == 0
    t = pattern.first + station[keep] * pattern.spacing / axis.length
    centre, tangent, side, _ = arc_frame(axis.length, axis.bend, 0, t)
    tangent, side = tangent @ axis.frame.T, side @ axis.frame.T
    # A slightly tilted plane through the shoot carries its two apparent ranks.
    across = np.cross([0.0, 0.0, 1.0], tangent)
    magnitude = np.linalg.norm(across, axis=1, keepdims=True)
    side *= np.where(np.sum(across * side, axis=1, keepdims=True) < 0, -1, 1)
    lateral = across + np.clip(0.16 - magnitude, 0, 0.16) * side
    lateral /= np.linalg.norm(lateral, axis=1, keepdims=True)
    lateral *= (2 * (station[keep] % 2) - 1)[:, None]
    radii = wood.radii(path)
    radius = radii[0] + (radii[1] - radii[0]) * t
    anchor = centre @ axis.frame.T + axis.origin + radius[:, None] * lateral

    rng = np.random.default_rng(axis.id ^ wood.seed)
    length = rng.uniform(*lengths, (count, 1))[keep]
    width = rng.uniform(*widths, (count, 1))[keep]
    if stride == 2:
        # Preserve the spray silhouette when individual needles become subpixel.
        width *= 4.0
    sweep = rng.uniform(0.21, 0.51, (count, 1))[keep]
    direction = sweep * tangent + np.sqrt(1 - sweep**2) * lateral
    width_axis = np.sqrt(1 - sweep**2) * tangent - sweep * lateral
    normal = np.cross(width_axis, direction)
    upright = np.where(normal[:, 2:] < 0, -1, 1)
    width_axis *= upright
    normal *= upright
    tip = anchor + length * (direction - 0.10 * normal)
    middle = anchor + 0.52 * length * direction
    # A narrow chord at the rounded apex is sufficient at needle scale.
    apex = (tip + 0.22 * width * width_axis, tip - 0.22 * width * width_axis) if blunt_tip else (tip,)
    return np.stack(
        (
            anchor,
            middle + 0.5 * width * width_axis,
            *apex,
            middle - 0.5 * width * width_axis,
        ),
        axis=1,
    )


def ribbon_mesh(plant, *, stride, lengths, widths, blunt_tip=False):
    ribbons = np.concatenate(
        [
            needle_ribbons(plant.wood, path, pattern, stride, lengths, widths, blunt_tip=blunt_tip)
            for path in plant.wood.paths()
            if (pattern := plant.patterns[len(path)]) is not None
        ]
    )
    count = ribbons.shape[1]
    offsets = count * np.arange(len(ribbons), dtype=np.int32)
    rim = np.arange(1, count - 1, dtype=np.int32)
    faces = np.column_stack((np.zeros_like(rim), rim, rim + 1))
    return ribbons.reshape(-1, 3), (faces + offsets[:, None, None]).reshape(-1, 3)
