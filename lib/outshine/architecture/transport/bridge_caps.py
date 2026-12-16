"""Join residual DEM road caps to existing asphalt without a second skin."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles


class RoadCapJoints:
    def __init__(self, pavement):
        self.pavement = tuple(pavement)
        self.surfaces = []

    def _include(self, triangles):
        xy = triangles[:, :, :2]
        self.surfaces.append((triangles, xy.min(axis=1), xy.max(axis=1)))

    def fit(self, footprint, elevation, *, ports=None):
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
        occupied = shapely.union_all(index.geometries)
        if ports is not None:
            overlaps = shapely.get_parts(footprint.intersection(occupied))
            ends = shapely.dwithin(overlaps, ports, CONTACT_TOLERANCE_M)
            if not ends.any():
                return footprint, elevation
            if not ends.all():
                occupied = shapely.union_all(overlaps[ends])
        remaining = polygonal_area(footprint.difference(occupied))

        def joined(xy):
            z = np.broadcast_to(elevation(xy), len(xy)).astype(float)
            point, face = index.query_nearest(
                shapely.points(xy), max_distance=CONTACT_TOLERANCE_M, all_matches=False
            )
            if ports is not None:
                touching = shapely.dwithin(
                    shapely.points(xy[point]), occupied, CONTACT_TOLERANCE_M
                )
                point, face = point[touching], face[touching]
            z[point] = height_on_triangles(xy[point, None], triangles[face])[:, 0]
            return z

        return remaining, joined

    def draw(self, meshes, footprint, elevation):
        remaining, joined = self.fit(footprint, elevation)
        if not remaining.is_empty:
            start = len(meshes.get("road", ((), ()))[0])
            add_polygon_cap(meshes, "road", remaining, joined)
            if "road" in meshes:
                added = np.asarray(meshes["road"][0][start:])
                if len(added):
                    self._include(added.reshape(-1, 3, 3))
        return remaining


class LayeredRoadCaps:
    """Reconcile repeated tile fragments before joining same-level approaches."""

    def __init__(self):
        self.fragments = defaultdict(list)
        self.ends = defaultdict(set)

    def add(self, layer, way, axis, footprint):
        key = layer, way
        self.fragments[key].append(footprint)
        for line in shapely.get_parts(axis):
            if line.geom_type == "LineString":
                self.ends[key].update((line.coords[0], line.coords[-1]))

    def draw(self, meshes, pavement, ground_axes, elevation):
        if not self.fragments:
            return
        ground = RoadCapJoints(pavement)
        nodes = set()
        for axis in ground_axes:
            nodes.update(map(tuple, shapely.get_coordinates(axis)))
        levels = defaultdict(lambda: RoadCapJoints(()))
        for key in sorted(self.fragments):
            level, way = key
            area = shapely.union_all(self.fragments[key])
            ports = self.ends[key] & nodes
            height = elevation
            if ports:
                area, height = ground.fit(
                    area, elevation, ports=shapely.MultiPoint(sorted(ports))
                )
            if area.is_empty:
                continue
            start = len(meshes.get("road", ((), ()))[1])
            remaining = levels[level].draw(meshes, area, height)
            stop = len(meshes.get("road", ((), ()))[1])
            if start < stop:
                yield way, remaining, slice(start, stop)
