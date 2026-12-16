"""Turned ceramics, sports balls and canvas goods in local display coordinates."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_members import circular_sweep

FINISH = (
    "green enamel",
    "ivory enamel #b36240",
    "ivory enamel",
    "green enamel #315874",
)


def _profile(rings, top, *, square=False):
    angle = np.arange(16) * (np.pi / 8)
    unit = np.column_stack((np.cos(angle), np.sin(angle)))
    if square:
        unit = np.sign(unit) * np.sqrt(np.abs(unit))
    points = []
    for z, width, depth in rings:
        xy = unit * [width, depth]
        points.append(
            np.column_stack((xy[:, 0], np.full(len(unit), z + top), xy[:, 1] - 0.21))
        )
    i = np.arange(len(unit))
    j = np.roll(i, -1)
    faces = []
    for band in range(len(rings) - 1):
        a, b = i + band * len(unit), j + band * len(unit)
        faces.append(
            np.column_stack(
                (a, a + len(unit), b, b, a + len(unit), b + len(unit))
            ).reshape(-1, 3)
        )
    cap = np.column_stack((np.zeros(len(i) - 2, dtype=int), i[1:-1], i[2:]))
    faces.extend((cap, cap[:, ::-1] + (len(rings) - 1) * len(unit)))
    return np.vstack(points), np.vstack(faces)


def pedestal_goods(use, variant, top):
    if use == "gift":
        neck = (0.06, 0.095, 0.05, 0.07)[variant]
        height = (0.39, 0.29, 0.47, 0.34)[variant]
        profile = [
            (0, 0.087),
            (0.12, 0.116),
            (0.36, 0.155),
            (0.61, 0.14),
            (0.84, neck),
            (0.98, neck),
            (1, neck + 0.012),
            (1, neck - 0.008),
            (0.84, neck - 0.012),
            (0.64, 0.10),
        ]
        yield FINISH[variant], *_profile([(z * height, r, r) for z, r in profile], top)
    elif use == "sports":
        radius = (0.12, 0.108, 0.115, 0.105)[variant]
        yield "painted iron", *_profile([(0, 0.08, 0.08), (0.045, 0.065, 0.065)], top)
        rings = [
            (radius * (1 + np.sin(t)), radius * np.cos(t), radius * np.cos(t))
            for t in np.linspace(-1.45, 1.45, 13)
        ]
        body, faces = _profile(rings, top + 0.045 - rings[0][0])
        latitude = (body[faces, 1].mean(axis=1) - top - 0.045) / radius - 1
        trim = ((latitude > -0.65) & (latitude < -0.4)) | (
            (latitude > 0.46) & (latitude < 0.76)
        )
        yield "book cloth", body, faces[trim]
        yield (
            ("ochre canvas", "ivory enamel", "pine canvas", "awning canvas")[variant],
            body,
            faces[~trim],
        )
    else:
        height = 0.32 if variant % 2 else 0.40
        fabric = ("pine canvas", "ochre canvas", "awning canvas", "book cloth")[variant]
        yield (
            fabric,
            *_profile(
                [(0, 0.15, 0.076), (0.04, 0.165, 0.09), (height, 0.20, 0.065)],
                top,
                square=True,
            ),
        )
        handles = MeshBuffers()
        t = np.linspace(0, np.pi, 11)
        for d in (-0.26, -0.16):
            line = np.column_stack(
                (
                    0.10 * np.cos(t),
                    top + height - 0.004 + 0.16 * np.sin(t),
                    np.full(len(t), d),
                )
            )
            circular_sweep(handles, line, [0, 0, 1], 0.011, "book linen", sides=6)
        handles.pack()
        yield "book linen", *handles["book linen"]
