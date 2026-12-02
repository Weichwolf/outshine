"""Reduce submerged kelp detail using the modeled water path."""

from dataclasses import dataclass

import numpy as np

from outshine.water.shore_grade import smoothstep


@dataclass(frozen=True, slots=True)
class KelpDetail:
    eye: np.ndarray
    focal: float
    extinction: float

    def pixel_scale(self, lower, upper):
        offset = np.maximum(np.maximum(lower - self.eye, self.eye - upper), 0)
        distance = np.maximum(0.05, np.linalg.norm(offset, axis=-1))
        return self.focal * np.exp(-self.extinction * distance) / distance


def detail_weight(pixels, pixel_range=(0.16, 0.64)):
    start, end = pixel_range
    return smoothstep(np.clip((pixels - start) / (end - start), 0, 1))


def detail_stipe(centres, radii, time, detail):
    # The odd interior rings anchor blade and float pairs on the stipe.
    rows = np.arange(2, centres.shape[-2] - 1, 2)
    before, after = centres[..., rows - 1, :], centres[..., rows + 1, :]
    middle = centres[..., rows, :]
    t = (time[..., rows] - time[..., rows - 1]) / (
        time[..., rows + 1] - time[..., rows - 1]
    )
    chord = before + t[..., None] * (after - before)
    error = np.linalg.norm(middle - chord, axis=-1)
    radius = radii[..., rows - 1, None]
    lower = np.minimum(np.minimum(before, after), middle) - radius
    upper = np.maximum(np.maximum(before, after), middle) + radius
    weight = detail_weight(error * detail.pixel_scale(lower, upper))
    keep = np.ones(radii.shape, dtype=bool)
    keep[..., rows] = weight > 0
    result = centres.copy()
    result[..., rows, :] = chord + weight[..., None] * (middle - chord)
    return result, keep


def detail_ribbons(vertices, roots, detail, *, pixel_range=(0.16, 0.64)):
    middle = vertices[:, 1::2]
    chord = (vertices[:, :-2:2] + vertices[:, 2::2]) * 0.5
    error = np.linalg.norm(middle - chord, axis=-1).max(axis=(1, 2))
    lower = roots - (0.82, 0.82, 0.25)
    upper = roots + (0.82, 0.82, 0.06)
    weight = detail_weight(error * detail.pixel_scale(lower, upper), pixel_range)
    fine = weight > 0
    middle[fine] = chord[fine] + weight[fine, None, None, None] * (
        middle[fine] - chord[fine]
    )
    return vertices[fine], vertices[~fine, ::2]


def detail_floats(centres, size, detail):
    extent = size[:, None] * 0.046
    pixels = 2 * extent[:, 0] * detail.pixel_scale(centres - extent, centres + extent)
    weight = detail_weight(pixels)
    keep = weight > 0
    return keep, size[keep] * weight[keep]
