"""Project fitted slab and traffic height bands into building footprints."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.contracts import HeightInterval, Mesh, Reservation
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.triangle_clip import clip_triangles

SLAB_DEPTH = 1.0
LOWER_CLEARANCE = {"path": 2.7, "track": 2.7, "rail": 5.4, "transit": 5.4}
OVERLAY_GRID_M = 1e-6


@dataclass(frozen=True)
class DeckClearance:
    owner_id: str
    footprint: shapely.Geometry
    surface: Mesh
    thickness_m: float
    headroom_m: float

    @cached_property
    def _panels(self):
        xyz = self.surface.vertices[self.surface.triangles]
        polygons = shapely.polygons(xyz[..., :2])
        active = shapely.area(polygons) > 0
        return xyz[active], shapely.STRtree(polygons[active])

    def reservation(self, outline, heights):
        xyz, index = self._panels
        candidates = index.query(outline, predicate="intersects")
        if not len(candidates):
            return None
        panels = xyz[candidates]
        low = heights.lower_m - self.headroom_m
        high = heights.upper_m + self.thickness_m
        stage = panels[..., 2]
        eligible = (stage.max(axis=1) > low) & (stage.min(axis=1) < high)
        if not eligible.any():
            return None
        panels = panels[eligible]
        points = panels.reshape(-1, 3)
        faces = np.arange(len(points)).reshape(-1, 3)
        points, faces = clip_triangles(points, faces, points[:, 2] - low)
        points, faces = clip_triangles(points, faces, high - points[:, 2])
        plan = shapely.polygons(points[faces, :2])
        plan = shapely.intersection(
            plan[shapely.area(plan) > 0], outline, grid_size=OVERLAY_GRID_M
        )
        footprint = polygonal_area(shapely.union_all(plan, grid_size=OVERLAY_GRID_M))
        if footprint.is_empty:
            return None
        stage = panels[..., 2]
        return Reservation(
            self.owner_id,
            footprint,
            HeightInterval(
                float(stage.min()) - self.thickness_m,
                float(stage.max()) + self.headroom_m,
            ),
            "bridge clearance",
        )


def support_reservation(owner, pier):
    return Reservation(
        owner,
        pier.footprint,
        HeightInterval(
            float(pier.foundation.vertices[:, 2].min()),
            float(pier.contact.upper_contact.vertices[:, 2].max()),
        ),
        "bridge support",
    )
