"""Minimum endpoint movement for two equal-width rectangular walk strips."""

from dataclasses import dataclass

import numpy as np

from outshine.contracts import Mesh


@dataclass(frozen=True, slots=True)
class WalkElbow:
    floor: Mesh
    contacts: np.ndarray
    inner_corner: np.ndarray


def fit_walk_elbow(points, heights, width, grade, crossfall, *, level_ends):
    """Fit an acute or right turn with transverse end sections.

    Only the centre of each end is pinned unless level_ends is requested.
    Each strip imposes its own longitudinal and transverse bounds, including
    in the overlap. Return None outside this model's geometric domain.
    """
    a, origin, b = np.asarray(points, float)
    z = np.asarray(heights, float)
    if not np.isfinite([*a, *origin, *b, *z, width, grade, crossfall]).all():
        return None
    legs = np.stack([a, b]) - origin
    lengths = np.linalg.norm(legs, axis=1)
    if width <= 0 or not 0 <= crossfall <= grade or min(lengths) <= 0:
        return None
    u, v = legs / lengths[:, None]
    det = u[0] * v[1] - u[1] * v[0]
    if abs(det) < 1e-8 or u @ v < -1e-12:
        return None
    radius = width / 2
    setback = radius * (1 + u @ v) / abs(det)
    runs = lengths - setback
    if min(runs) <= 0:
        return None
    inner = np.sign(det) * np.array([[-u[1], u[0]], [v[1], -v[0]]])
    corner = origin + setback * u + radius * inner[0]

    # From each end to the common inner corner, the axial run and
    # transverse offset bound the rise independently. A level section
    # lets us start directly opposite the corner, at zero offset.
    fall = 0.0 if level_ends else crossfall
    reach = runs * grade + radius * fall
    span = reach.sum()
    difference = z[0] - z[1]
    scale = np.clip(difference / span, -1, 1) if span else 0.0
    movement = max(0.0, abs(difference) - span) / 2
    contacts = z - np.sign(difference) * movement * np.array([1, -1])
    middle = contacts[0] - scale * reach[0]

    # Split the common plane on the angle bisector. Its crossfall in
    # each frame is +/- scale*fall and its axial grade has magnitude
    # |scale|*fall*tan(angle/2) <= grade. Beyond the overlap, keep the
    # crossfall and use scale*grade. This attains both bounds together.
    vertices = [[*origin, middle], [*corner, middle]]
    faces = []
    for i, (end, normal) in enumerate(zip((a, b), inner, strict=True)):
        dz = (1 - 2 * i) * scale * radius * fall
        offset = radius * normal
        j = len(vertices)
        vertices.extend(
            [
                [*(origin - offset), middle + dz],
                [*(corner - 2 * offset), middle + 2 * dz],
                [*(end - offset), contacts[i] + dz],
                [*(end + offset), contacts[i] - dz],
            ]
        )
        faces.extend(
            [[0, j, j + 1], [0, j + 1, 1], [1, j + 1, j + 2], [1, j + 2, j + 3]]
        )
    triangles = np.array(faces).reshape(2, 4, 3)
    flip = int(det > 0)
    triangles[flip] = triangles[flip, :, ::-1]
    return WalkElbow(
        Mesh(np.array(vertices), triangles.reshape(-1, 3)), contacts, corner
    )
