"""Project the solved terrain into wall coordinates for opening clearance."""

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import ROUTE_MATERIALS, SOIL_MATERIALS

# The ribbon includes both the recess behind the wall and the projecting sill.
OPENING_DEPTH_M = 0.18
GROUND_GAP_M = 0.012


class WallGround:
    def __init__(self, surfaces):
        ground = [
            np.asarray(points)[np.asarray(faces)]
            for name, (points, faces) in surfaces.items()
            if name in (*SOIL_MATERIALS, *ROUTE_MATERIALS) and len(faces)
        ]
        self._index_triangles(np.concatenate(ground) if ground else np.empty((0, 3, 3)))

    @classmethod
    def cropped(cls, surfaces, bounds):
        return cls(
            {
                name: crop_triangles(np.asarray(points), np.asarray(faces), bounds)
                for name, (points, faces) in surfaces.items()
                if name in (*SOIL_MATERIALS, *ROUTE_MATERIALS) and len(faces)
            }
        )

    @classmethod
    def from_triangles(cls, xyz):
        ground = cls.__new__(cls)
        ground._index_triangles(xyz)
        return ground

    def _index_triangles(self, xyz):
        normals = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
        valid = np.abs(normals[:, 2]) > 1e-10
        self.origins = xyz[valid, 0]
        self.maximum = xyz[valid, :, 2].max(axis=1)
        self.slopes = -normals[valid, :2] / normals[valid, 2, None]
        self.index = shapely.STRtree(shapely.polygons(xyz[valid, :, :2]))

    def _intersection_heights(self, shape, hits, *, tolerance=0.0):
        panels = self.index.geometries[hits]
        if tolerance:
            panels = shapely.buffer(panels, tolerance, quad_segs=16)
        pieces = shapely.intersection(panels, shape)
        xy, owners = shapely.get_coordinates(pieces, return_index=True)
        parents = hits[owners]
        origins = self.origins[parents]
        heights = origins[:, 2] + np.einsum(
            "ij,ij->i", xy - origins[:, :2], self.slopes[parents]
        )
        return xy, owners, heights

    def minimum(self, edge):
        hits = self.index.query(edge, "intersects")
        _, _, heights = self._intersection_heights(edge, hits)
        return float(heights.min(initial=np.inf))

    def _covers(self, shape, hits):
        return bool(len(hits)) and (
            shapely.union_all(self.index.geometries[hits])
            .buffer(CONTACT_TOLERANCE_M)
            .covers(shape)
        )

    def height_range(self, shape):
        hits = self.index.query(shape, "intersects")
        tolerance = 0.0
        if not self._covers(shape, hits):
            tolerance = CONTACT_TOLERANCE_M
            hits = self.index.query(shape, "dwithin", distance=tolerance)
            if not self._covers(shape, hits):
                return None
        _, _, heights = self._intersection_heights(shape, hits, tolerance=tolerance)
        return (float(heights.min()), float(heights.max())) if len(heights) else None

    def heights(self, points, *, tolerance=CONTACT_TOLERANCE_M):
        sites, faces = self.index.query(
            shapely.points(points), "dwithin", distance=tolerance
        )
        origins = self.origins[faces]
        levels = origins[:, 2] + np.einsum(
            "ij,ij->i", points[sites] - origins[:, :2], self.slopes[faces]
        )
        heights = np.full(len(points), -np.inf)
        np.maximum.at(heights, sites, levels)
        return heights

    def open_floor(
        self, footprint, origin, level, gradient, *, support_depth=None, cut_depth=0.0
    ):
        hits = self.index.query(footprint, "intersects")
        if support_depth is not None and not self._covers(footprint, hits):
            return None
        if not len(hits):
            return footprint
        xy, owners, heights = self._intersection_heights(footprint, hits)
        offset = heights - (level + (xy - origin) @ gradient)
        if np.any(offset > cut_depth + CONTACT_TOLERANCE_M):
            return None
        if support_depth is not None and np.any(offset < -support_depth):
            return None
        deviation = np.zeros(len(hits))
        np.maximum.at(deviation, owners, abs(offset))
        contact = self.index.geometries[hits[deviation <= CONTACT_TOLERANCE_M]]
        return (
            footprint.difference(shapely.union_all(contact))
            if len(contact)
            else footprint
        )

    def buried(self, a, b, bottom, top, *, clearance=GROUND_GAP_M):
        length = np.linalg.norm(b - a)
        if length < 0.01 or not len(self.index):
            return None
        axis = (b - a) / length
        across = axis[::-1] * [1, -1] * OPENING_DEPTH_M
        strip = shapely.Polygon([a + across, b + across, b - across, a - across])
        hits = self.index.query(strip, "intersects")
        hits = hits[self.maximum[hits] + clearance > bottom]
        if not len(hits):
            return None
        xy, owners, heights = self._intersection_heights(strip, hits)
        if not len(owners):
            return None
        u = np.clip((xy - a) @ axis, 0, length)
        profile = np.column_stack((u, heights + clearance))
        cuts = []
        for points in np.split(profile, np.flatnonzero(np.diff(owners)) + 1):
            if points[:, 1].max() <= bottom:
                continue
            start, stop = points[:, 0].min(), points[:, 0].max()
            if stop - start < 1e-8:
                continue
            support = np.vstack((points, [start, bottom - 1], [stop, bottom - 1]))
            cuts.append(shapely.MultiPoint(support).convex_hull)
        if not cuts:
            return None
        return shapely.union_all(cuts).intersection(shapely.box(0, bottom, length, top))
