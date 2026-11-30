"""Blend footpath shoulders into the mapped ground at their edges."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.aeolian_sand import SAND_PROFILES

from .ground_surface import TRAIL_SHOULDER_M, shared_edges
from .native_tracks import native_footpaths

OPEN_SOIL_FOOTPATH = "footpath on mineral soil"
TRAIL_BLEND_TARGETS = {
    "footpath adjoining meadow": "meadow",
    "footpath adjoining grass": "grass",
    OPEN_SOIL_FOOTPATH: "ground",
}
DUNE_TRAIL_SHOULDERS = {
    (profile.sand, material): f"{material} on {profile.sand}"
    for profile in SAND_PROFILES.values()
    if profile.vegetation_margin_m and profile.tread_transition_m
    for material, target in TRAIL_BLEND_TARGETS.items()
    if target in profile.vegetation_surfaces
}
DUNE_TRAIL_SURFACES = frozenset(DUNE_TRAIL_SHOULDERS.values())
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

    def weights(self, vertices, wear, *, turf=None):
        xy = np.asarray(vertices)[:, :2]
        distance = shapely.distance(shapely.points(xy), self.edges)
        native = shapely.intersects_xy(self.native, *xy.T)
        width = np.where(native, 0.52 + 0.20 * wear, 0.20 + 0.15 * wear)
        if turf is not None:
            width += turf * np.where(native, 0.11, 0.23)
        return np.clip(1 - distance / width, 0, 1).astype("f4")


def trail_shoulders(path, features, reserved, vegetation, *, sand=None):
    margin = TRAIL_SHOULDER_M + NATIVE_BREAKS_M[-1]
    protected = reserved.buffer(margin, quad_segs=4)
    soil_reserve = protected.union(
        shapely.union_all(list(vegetation.values())).buffer(margin, quad_segs=4)
    )
    meadow = vegetation["meadow"]
    neighbours = {
        "meadow": meadow,
        "grass": vegetation["grass"].difference(meadow),
    }
    edges = {
        ground: shared_edges(path, area.difference(path), protected)
        for ground, area in neighbours.items()
    }
    edges["ground"] = path.boundary.difference(soil_reserve)
    if sand is not None:
        edges = {name: edge.difference(sand) for name, edge in edges.items()}
    if all(edge.is_empty for edge in edges.values()):
        return {}
    native = native_footpaths(features, path).buffer(1e-5, quad_segs=2)
    return {
        material: OpenTrailShoulders(edges[target], native)
        for material, target in TRAIL_BLEND_TARGETS.items()
        if not edges[target].is_empty
    }
