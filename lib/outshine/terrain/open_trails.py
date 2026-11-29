"""Blend exposed footpath shoulders into the adjoining mineral soil."""

from dataclasses import dataclass

import numpy as np
import shapely

from .ground_surface import TRAIL_SHOULDER_M
from .native_tracks import native_footpaths

OPEN_SOIL_FOOTPATH = "footpath on mineral soil"
NATIVE_BREAKS_M = (0.34, 0.74)
GRAVEL_BREAKS_M = (0.16, 0.35)


@dataclass(frozen=True, slots=True)
class OpenTrailShoulders:
    edges: shapely.Geometry
    native: shapely.Geometry

    def breaks(self, path):
        native = self.edges.intersection(self.native)
        gravel = self.edges.difference(self.native)
        return [
            edge.buffer(width, quad_segs=4).boundary.intersection(path)
            for edge, widths in ((native, NATIVE_BREAKS_M), (gravel, GRAVEL_BREAKS_M))
            if not edge.is_empty
            for width in widths
        ]

    def weights(self, vertices, wear):
        xy = np.asarray(vertices)[:, :2]
        distance = shapely.distance(shapely.points(xy), self.edges)
        native = shapely.intersects_xy(self.native, *xy.T)
        width = np.where(native, 0.52 + 0.20 * wear, 0.20 + 0.15 * wear)
        return np.clip(1 - distance / width, 0, 1).astype("f4")


def open_trail_shoulders(path, features, reserved):
    if path.is_empty:
        return None
    # Keep both materials' transition widths clear of the adjoining contact.
    margin = TRAIL_SHOULDER_M + NATIVE_BREAKS_M[-1]
    edges = path.boundary.difference(reserved.buffer(margin, quad_segs=4))
    if edges.is_empty:
        return None
    native = native_footpaths(features, path)
    return OpenTrailShoulders(edges, native.buffer(1e-5, quad_segs=2))
