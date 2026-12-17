"""Join residual DEM road caps to existing asphalt without a second skin."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import (
    MeshBuffers,
    add_polygon_cap,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles

from .road_cap_grades import grade_approach


class RoadCapJoints:
    def __init__(self, pavement):
        self.pavement = tuple(pavement)
        self.surfaces = []

    def _include(self, triangles):
        xy = triangles[:, :, :2]
        self.surfaces.append((triangles, xy.min(axis=1), xy.max(axis=1)))

    def fit(self, footprint, elevation, *, ports=None, contacts=None):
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
        if contacts is not None:
            contacts.append(occupied)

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

    def draw(self, meshes, footprint, elevation, *, profile=None):
        contacts = []
        remaining, joined = self.fit(footprint, elevation, contacts=contacts)
        cap = MeshBuffers()
        add_polygon_cap(cap, "road", remaining, joined)
        if "road" not in cap:
            return shapely.Polygon()
        vertices, faces = cap["road"]
        triangles = np.asarray(vertices)[faces]
        valid = (
            shapely.area(shapely.polygons(triangles[:, :, :2])) > CONTACT_TOLERANCE_M**2
        )
        if not valid.any():
            return shapely.Polygon()
        triangles = triangles[valid]
        points = triangles.reshape(-1, 3)
        indices = np.arange(len(points)).reshape(-1, 3)
        if profile is not None and contacts:
            centres = triangles[:, :, :2].mean(axis=1)
            for part in shapely.get_parts(remaining):
                inside = shapely.contains_xy(part, *centres.T)
                if inside.any():
                    grade_approach(
                        (points, indices), [inside], contacts[0], [profile], span=True
                    )
        self._include(triangles)
        meshes.add("road", points, indices)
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
        self.axes = defaultdict(set)
        self.grades = {}
        self.fragments = defaultdict(list)
        self.ends = defaultdict(set)
        self.cropped = {}

    def ribbon(self, axis, layer, width):
        half = width / 2
        rounds = [
            shapely.Point(end).buffer(half, quad_segs=4)
            for line in shapely.get_parts(axis)
            for end in (line.coords[0], line.coords[-1])
            if (layer, end) in self.junctions
        ]
        return shapely.union_all([axis.buffer(half, cap_style="flat"), *rounds])

    def add(self, layer, way, axis, footprint, *, grade=None, extent=None, width=None):
        key = layer, way
        self.fragments[key].append(footprint)
        if grade is not None:
            self.grades[key] = grade
        for line in shapely.get_parts(axis):
            if line.geom_type == "LineString":
                self.axes[key].add(line)
                for end in (line.coords[0], line.coords[-1]):
                    self.ends[key].add(end)
                    if (
                        extent is not None
                        and width
                        and not extent.covers(shapely.Point(end))
                    ):
                        self.cropped[key, end] = width / 2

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
        anchors = defaultdict(list)
        for key in sorted(self.fragments):
            level, way = key
            area = shapely.union_all(self.fragments[key])
            ports = self.ends[key] & nodes
            height = elevation
            if ports:
                area, height = ground.fit(
                    area,
                    elevation,
                    ports=shapely.union_all(
                        [
                            shapely.Point(end).buffer(self.cropped[key, end])
                            if (key, end) in self.cropped
                            else shapely.Point(end)
                            for end in sorted(ports)
                        ]
                    ),
                    contacts=anchors[level],
                )
            if area.is_empty:
                continue
            start = len(meshes.get("road", ((), ()))[1])
            remaining = levels[level].draw(meshes, area, height)
            stop = len(meshes.get("road", ((), ()))[1])
            if start < stop:
                if level > 0:
                    surfaces[level].append((remaining, slice(start, stop), key))
                    if height is not elevation:
                        contacts[level].append(remaining)
                yield way, remaining, slice(start, stop)
        for level, ends in contacts.items():
            parts = shapely.get_parts(
                shapely.union_all([area for area, _, _ in surfaces[level]])
            )
            connected = shapely.union_all(
                parts[shapely.intersects(parts, shapely.union_all(ends))]
            )
            areas, sections, keys = zip(*surfaces[level], strict=True)
            index = shapely.STRtree(areas)
            for part in shapely.get_parts(connected):
                group = []
                profiles = []
                for i in sorted(index.query(part, "intersects")):
                    polygons = shapely.get_parts(areas[i])
                    joined = polygons[
                        shapely.covers(part, shapely.point_on_surface(polygons))
                    ]
                    if len(joined):
                        self.approaches.append((shapely.union_all(joined), sections[i]))
                        if len(joined) == len(polygons) and keys[i] in self.grades:
                            group.append(sections[i])
                            profiles.append(
                                (
                                    self.grades[keys[i]],
                                    sorted(
                                        self.axes[keys[i]], key=lambda axis: axis.wkb
                                    ),
                                )
                            )
                        else:
                            profiles.append(None)
                if group and None not in profiles:
                    grade_approach(
                        meshes["road"],
                        group,
                        shapely.union_all(anchors[level]),
                        profiles,
                    )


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
        shared, owner = shapely.get_parts(
            shapely.intersection(lines[edge], panels[face]), return_index=True
        )
        valid = shapely.length(shared) > CONTACT_TOLERANCE_M
        if not valid.any():
            continue
        ends = shapely.get_coordinates(shapely.get_point(shared[valid, None], [0, -1]))
        ends = ends.reshape(-1, 2, 2)
        source = owner[valid]
        upper = edges[edge[source]]
        delta = upper[:, 1] - upper[:, 0]
        length = np.sum(delta[:, :2] ** 2, axis=1)
        u = (
            np.einsum("ijk,ik->ij", ends - upper[:, :1, :2], delta[:, :2])
            / length[:, None]
        )
        rim = upper[:, :1] + u[:, :, None] * delta[:, None, :]
        z = height_on_triangles(ends, xyz[nearby][face[source]])
        vertical_faces(meshes, "retaining wall", *_retaining_panels(rim, z))
