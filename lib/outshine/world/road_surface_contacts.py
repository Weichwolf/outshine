"""Measure contacts against the faces emitted by each road structure."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)

from .geometry_products import RoadBridgeSurface
from .road_overpass_replacements import _coverage, _surface


def owned_road_surface(world, record, material, area, *, underside=False):
    section = record.faces.get(material)
    if section is None or material not in world:
        return None, shapely.Polygon()
    vertices, faces = map(np.asarray, world[material])
    return _surface(
        {material: (vertices, faces[section])}, material, area, underside=underside
    )


@dataclass(frozen=True, slots=True)
class RoadHeadroom:
    footprint: shapely.Geometry
    points: np.ndarray
    clearance: np.ndarray
    coverage: shapely.Geometry

    def covers(self, area, minimum_m):
        return (
            len(self.clearance) > 0
            and self.clearance.min() >= minimum_m - CONTACT_TOLERANCE_M
            and self.coverage.covers(area)
        )


def _surface_coverage(mesh, footprint):
    """Allow half a Float32 coordinate step only on faces that use that grid."""
    xy = mesh.vertices[:, :2]
    single = xy.astype(np.float32)
    rounded = np.all(single == xy, axis=1)[mesh.triangles].all(axis=1)
    coverage = footprint.buffer(CONTACT_TOLERANCE_M)
    if rounded.any():
        faces = mesh.triangles[rounded]
        coordinates = single[faces]
        rounding = (
            np.linalg.norm(np.spacing(abs(coordinates).max(axis=(0, 1))).astype(float))
            / 2
        )
        rounded_footprint = (
            footprint if rounded.all() else _coverage(mesh.vertices, faces, footprint)
        )
        coverage = coverage.union(
            rounded_footprint.buffer(CONTACT_TOLERANCE_M + rounding)
        )
    return coverage


def measured_road_headroom(world, upper, lower, area):
    roof, ceiling = owned_road_surface(
        world, upper, "bridge deck", area, underside=True
    )
    material = (
        lower.network.road_material if isinstance(lower, RoadBridgeSurface) else "road"
    )
    floor, pavement = owned_road_surface(world, lower, material, area)
    if roof is None or floor is None:
        empty = shapely.Polygon()
        return RoadHeadroom(empty, np.empty((0, 2)), np.empty(0), empty)
    footprint = polygonal_area(pavement.intersection(ceiling))
    xy, high, low = surface_overlay(roof, floor, footprint)
    clearance = face_height(roof, high, xy) - face_height(floor, low, xy)
    coverage = footprint.buffer(CONTACT_TOLERANCE_M)
    if not coverage.covers(area):
        coverage = _surface_coverage(roof, ceiling).intersection(
            _surface_coverage(floor, pavement)
        )
    return RoadHeadroom(footprint, xy, clearance, coverage)
