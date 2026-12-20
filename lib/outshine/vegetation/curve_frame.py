"""Arc-length centrelines and transported frames, local Y forward."""

import numpy as np

from .vector3 import cross3

_QUADRATURE_POINTS, _QUADRATURE_WEIGHTS = np.polynomial.legendre.leggauss(8)
_QUADRATURE_POINTS = (_QUADRATURE_POINTS + 1) / 2
_QUADRATURE_WEIGHTS /= 2


def arc_frame(length, bend, twist, t, *, tip_bend=None):
    t = np.asarray(t, dtype=np.float64)
    angle, roll = bend * t, twist * t
    zeros = np.zeros_like(t)
    if tip_bend is None or np.array_equal(tip_bend, bend):
        y = length * t * np.sinc(angle / np.pi)
        z = length * bend * t * t / 2 * np.sinc(angle / (2 * np.pi)) ** 2
    else:
        # Curvature varies linearly in arc length. Integrate the unit tangent.
        change = (tip_bend - bend) / 2
        samples = t[..., None] * _QUADRATURE_POINTS
        headings = samples * (np.asarray(bend)[..., None] + np.asarray(change)[..., None] * samples)
        y = length * t * (np.cos(headings) @ _QUADRATURE_WEIGHTS)
        z = length * t * (np.sin(headings) @ _QUADRATURE_WEIGHTS)
        angle = t * (bend + change * t)
    centre = np.stack((zeros, y, z), axis=-1)
    tangent = np.stack((zeros, np.cos(angle), np.sin(angle)), axis=-1)
    lateral = np.stack(
        (np.cos(roll), -np.sin(roll) * np.sin(angle), np.sin(roll) * np.cos(angle)),
        axis=-1,
    )
    normal = cross3(lateral, tangent)
    return centre, tangent, lateral, normal
