"""Join residual DEM road caps to existing asphalt without a second skin."""

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles


class RoadCapJoints:
    def __init__(self, pavement):
        self.pavement = tuple(pavement)
        self.surfaces = []

    def _include(self, triangles):
        xy = triangles[:, :, :2]
        self.surfaces.append((triangles, xy.min(axis=1), xy.max(axis=1)))

    def _fit(self, footprint, elevation):
        if not self.surfaces:
            for vertices, faces in self.pavement:
                if len(faces):
                    self._include(vertices[faces])
        lo, hi = np.asarray(footprint.bounds).reshape(2, 2)
        nearby = [
            triangles[((lower <= hi) & (upper >= lo)).all(axis=1)]
            for triangles, lower, upper in self.surfaces
        ]
        if not any(map(len, nearby)):
            return footprint, elevation
        triangles = np.concatenate(nearby)
        panels = shapely.polygons(triangles[:, :, :2])
        keep = (shapely.area(panels) > 0) & shapely.intersects(panels, footprint)
        if not keep.any():
            return footprint, elevation
        triangles = triangles[keep]
        index = shapely.STRtree(panels[keep])
        remaining = footprint.difference(shapely.union_all(index.geometries))

        def joined(xy):
            z = np.broadcast_to(elevation(xy), len(xy)).astype(float)
            point, face = index.query_nearest(
                shapely.points(xy), max_distance=CONTACT_TOLERANCE_M, all_matches=False
            )
            z[point] = height_on_triangles(xy[point, None], triangles[face])[:, 0]
            return z

        return remaining, joined

    def draw(self, meshes, footprint, elevation):
        remaining, joined = self._fit(footprint, elevation)
        if not remaining.is_empty:
            start = len(meshes.get("road", ((), ()))[0])
            add_polygon_cap(meshes, "road", remaining, joined)
            if "road" in meshes:
                added = np.asarray(meshes["road"][0][start:])
                if len(added):
                    self._include(added.reshape(-1, 3, 3))
        return remaining
