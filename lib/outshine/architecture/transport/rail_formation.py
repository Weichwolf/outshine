"""Fitted rail support shared by approaches, deck switches and ground contacts."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.sampling import SURFACE_QUERY_LIMIT, SurfaceSampler

from .rail_hardware import RailRecipe
from .rail_parameters import RAIL_CONTACT_TOLERANCE_M
from .rail_turnouts import TrackLayout


@dataclass(frozen=True)
class RailFormation:
    footprint: shapely.Polygon
    centreline: np.ndarray
    surface: SurfaceSampler
    running_axes: tuple[shapely.LineString, ...] = ()
    open_ends: tuple[shapely.LineString, ...] = ()
    layout: TrackLayout | None = None
    deck_hardware: tuple[tuple[int, shapely.LineString], ...] = ()
    gauge_m: float = RailRecipe().gauge_m
    replaced_road: shapely.Geometry | None = None

    @property
    def retaining_edge(self):
        boundary = self.footprint.boundary
        if not self.open_ends:
            return boundary
        openings = shapely.union_all(self.open_ends).buffer(
            RAIL_CONTACT_TOLERANCE_M, cap_style="square"
        )
        return boundary.difference(openings)

    @property
    def breaks(self):
        mesh = self.surface.mesh
        return shapely.get_parts(
            shapely.union_all(
                shapely.boundary(shapely.polygons(mesh.vertices[mesh.triangles, :2]))
            )
        )

    def heights(self, ground):
        z = np.empty(len(ground))
        for start in range(0, len(ground), SURFACE_QUERY_LIMIT):
            batch = slice(start, start + SURFACE_QUERY_LIMIT)
            z[batch] = self.surface.partition_heights(ground[batch, :2])
        if not np.isfinite(z).all():
            raise ValueError("Unresolved rail approach surface")
        return z
