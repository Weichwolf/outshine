"""Join residual DEM road caps to existing asphalt without a second skin."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import (
    add_polygon_cap,
    boundary_edges,
    vertical_faces,
)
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

    def __init__(self, axes=()):
        owners = defaultdict(set)
        for layer, way, axis in axes:
            for line in shapely.get_parts(axis):
                if line.geom_type == "LineString":
                    for point in (line.coords[0], line.coords[-1]):
                        owners[layer, point].add(way)
        self.junctions = {key for key, ways in owners.items() if len(ways) > 1}
        self.approaches = []
        self.fragments = defaultdict(list)
        self.ends = defaultdict(set)

    def ribbon(self, axis, layer, width):
        half = width / 2
        rounds = [
            shapely.Point(end).buffer(half, quad_segs=4)
            for line in shapely.get_parts(axis)
            for end in (line.coords[0], line.coords[-1])
            if (layer, end) in self.junctions
        ]
        return shapely.union_all([axis.buffer(half, cap_style="flat"), *rounds])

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
        surfaces = defaultdict(list)
        contacts = defaultdict(list)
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
                if level > 0:
                    surfaces[level].append((remaining, slice(start, stop)))
                    if height is not elevation:
                        contacts[level].append(remaining)
                yield way, remaining, slice(start, stop)
        for level, ends in contacts.items():
            parts = shapely.get_parts(
                shapely.union_all([area for area, _ in surfaces[level]])
            )
            connected = shapely.union_all(
                parts[shapely.intersects(parts, shapely.union_all(ends))]
            )
            for area, section in surfaces[level]:
                polygons = shapely.get_parts(area)
                joined = polygons[
                    shapely.covers(connected, shapely.point_on_surface(polygons))
                ]
                if len(joined):
                    self.approaches.append((shapely.union_all(joined), section))


def road_cut_walls(meshes, area, roads, soil):
    """Close each exposed cut at the breaks of both asphalt and soil."""
    from .retaining_contacts import _retaining_panels

    edges = roads[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
    edges = boundary_edges(edges, area.boundary)
    if not len(edges):
        return
    lines = shapely.linestrings(edges[:, :, :2])
    index = shapely.STRtree(lines)
    lo, hi = np.asarray(area.bounds).reshape(2, 2)
    for vertices, faces in soil:
        xyz = np.asarray(vertices)[np.asarray(faces)]
        xy = xyz[:, :, :2]
        nearby = ((xy.min(axis=1) <= hi) & (xy.max(axis=1) >= lo)).all(axis=1)
        panels = shapely.polygons(xy[nearby])
        face, edge = index.query(panels, "intersects")
        keep = shapely.area(panels[face]) > CONTACT_TOLERANCE_M**2
        face, edge = face[keep], edge[keep]
        shared = shapely.intersection(lines[edge], panels[face])
        valid = shapely.length(shared) > CONTACT_TOLERANCE_M
        if not valid.any():
            continue
        ends = shapely.get_coordinates(shared[valid]).reshape(-1, 2, 2)
        upper = edges[edge[valid]]
        delta = upper[:, 1] - upper[:, 0]
        length = np.sum(delta[:, :2] ** 2, axis=1)
        u = (
            np.einsum("ijk,ik->ij", ends - upper[:, :1, :2], delta[:, :2])
            / length[:, None]
        )
        rim = upper[:, :1] + u[:, :, None] * delta[:, None, :]
        z = height_on_triangles(ends, xyz[nearby][face[valid]])
        vertical_faces(meshes, "retaining wall", *_retaining_panels(rim, z))
