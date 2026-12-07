"""Generate the interior of an already planned, fully covered road bore."""

from dataclasses import dataclass
from math import ceil

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles

from .bridge_passages import PROFILE_SPACING_M, route_sections
from .passage_pavement import section_strip
from .road_tunnels import MINIMUM_CLEARANCE

MAXIMUM_SECTIONS = 512


@dataclass(frozen=True, slots=True)
class BuriedRoad:
    axis: shapely.LineString
    sections: np.ndarray
    footprint: shapely.Polygon

    def surfaces(self, floor_m, clearance_m):
        if (
            not np.isfinite([floor_m, clearance_m]).all()
            or clearance_m < MINIMUM_CLEARANCE
        ):
            raise ValueError("A road bore needs a finite floor and vehicle clearance")
        floor, faces = section_strip(self.sections, (0, 1), floor_m)
        lining, panels = section_strip(
            self.sections,
            (0, 0, 1, 1),
            floor_m + np.array([0, clearance_m, clearance_m, 0]),
        )
        return (
            ("road", floor, faces[:, ::-1]),
            ("tunnel concrete", lining, panels),
        )


def level_road_bore(axis, width_m):
    if (
        axis.geom_type != "LineString"
        or axis.is_empty
        or axis.is_ring
        or not axis.is_simple
        or not np.isfinite(axis.length)
        or not np.isfinite(width_m)
        or width_m <= 0
    ):
        return None
    if ceil(axis.length / PROFILE_SPACING_M) + len(axis.coords) > MAXIMUM_SECTIONS:
        return None
    result = route_sections(axis, width_m, spread_miters=True)
    if result is None:
        return None
    _, sections, _, footprint = result
    return BuriedRoad(axis, sections, footprint)


def crop_road_bore(bore, floor_m, clearance_m, project, bounds):
    for material, vertices, faces in bore.surfaces(floor_m, clearance_m):
        vertices[:, :2] = project(vertices[:, :2])
        vertices, faces = crop_triangles(vertices, faces, bounds)
        yield material, vertices, faces
