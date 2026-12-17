"""Wheel-polished running bands on the fitted embedded rail tops."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

from .pavement_paint import surface_inlays
from .tram_rails import RAIL_HEAD_WIDTH_M

RUNNING_BAND_M = 0.030


def _batch(name, vertices, faces):
    used, indices = np.unique(faces, return_inverse=True)
    return name, vertices[used], indices.reshape(-1, 3)


@dataclass(frozen=True, slots=True)
class EmbeddedRailHeads:
    tops: slice
    footprint: BaseGeometry

    def finishes(self, vertices, faces, eye, focal):
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        outside = np.concatenate((faces[: self.tops.start], faces[self.tops.stop :]))
        if len(outside):
            yield _batch("rail head", vertices, outside)
        tops = faces[self.tops]
        # Resolve the band while it spans at least half a pixel at normal incidence.
        reach = 2 * focal * RUNNING_BAND_M
        xyz = vertices[tops]
        delta = np.maximum(np.maximum(xyz.min(axis=1) - eye, eye - xyz.max(axis=1)), 0)
        near = np.einsum("ij,ij->i", delta, delta) <= reach**2
        if not near.all():
            yield _batch("worn rail", vertices, tops[~near])
        if not near.any():
            return
        xy = xyz[near, :, :2].reshape(-1, 2)
        window = shapely.box(*xy.min(axis=0), *xy.max(axis=0)).buffer(RAIL_HEAD_WIDTH_M)
        inset = (RAIL_HEAD_WIDTH_M - RUNNING_BAND_M) / 2
        bands = shapely.get_parts(self.footprint.intersection(window).buffer(-inset))
        base, points, cells = _batch("rail shoulder", vertices, tops[near])
        if not len(bands):
            yield base, points, cells
            return
        yield from surface_inlays(
            points,
            cells,
            (slice(0, near.sum()),),
            bands,
            base,
            "rail running band",
        )
