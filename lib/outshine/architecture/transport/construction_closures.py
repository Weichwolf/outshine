"""Mount portable barriers at mapped public approaches into roadworks."""

from itertools import pairwise
from math import ceil

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.elevated_rail import TRACK_HALF_WIDTH
from outshine.architecture.transport.route_class import route_class
from outshine.architecture.transport.route_tiles import geography
from outshine.geometry.mesh_members import rectangular_member
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    ROAD_WIDTH,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)

GROUND_ROAD = ("land", 0, "", "", False)
SKID_HALF_M = 0.24
PANEL_MATERIALS = ("work zone orange", "work zone white")


def fit_unfinished_paths(paved, rail_courses):
    """Stop unfinished path paving outside the running tracks on the same level."""
    tracks = None
    for geometry, tags in paved:
        if (
            tags.get("class") == "path_construction"
            and (width := at_grade_width(tags)) is not None
            and geometry.geom_type in ("LineString", "MultiLineString")
        ):
            if tracks is None:
                tracks = shapely.STRtree([axis for _, axis in rail_courses])
            reach = TRACK_HALF_WIDTH + width / 2
            nearby = tracks.query(geometry, "dwithin", distance=reach)
            if nearby.size:
                clearance = shapely.union_all(
                    shapely.buffer(tracks.geometries[nearby], reach)
                )
                geometry = geometry.difference(clearance)
                if geometry.is_empty:
                    continue
        yield geometry, tags


def closed_road_entries(graph, project):
    works = []
    for path in graph.paths:
        route = path.attributes
        if route.domain != GROUND_ROAD or route.public_modes:
            continue
        kind = route_class(dict(route.tags))
        if kind in ROAD_WIDTH and kind != "path" and route.kind != kind:
            works.append((path, ROAD_WIDTH[kind]))
    if not works:
        return
    approaches = {
        node
        for path in graph.paths
        if path.attributes.domain == GROUND_ROAD
        and path.attributes.kind in ROAD_WIDTH
        and path.attributes.public_modes.intersection(("motor", "bus"))
        for node in path.nodes
        if node.cut is None
    }
    for path, width in works:
        for nodes in (path.nodes, path.nodes[::-1]):
            if nodes[0] in approaches:
                lonlat = np.asarray([geography(node.point) for node in nodes])
                yield shapely.LineString(project(*lonlat.T)), width


def barrier_site(line, width, station, extent, paths, occupied, ground):
    segment = substring(line, station - SKID_HALF_M, station + SKID_HALF_M)
    if segment.geom_type != "LineString" or len(segment.coords) != 2:
        return None
    start, end = np.asarray(segment.coords)
    along = (end - start) / segment.length
    across = along[::-1] * [-1, 1]
    centre = (start + end) * 0.5
    half_width = width * 0.5 - 0.1
    band = shapely.Polygon(
        [
            start - half_width * across,
            start + half_width * across,
            end + half_width * across,
            end - half_width * across,
        ]
    )
    if (
        not extent.covers(band)
        or paths.query(band, "intersects").size
        or occupied.intersects(band)
    ):
        return None
    span = 2 * half_width - 0.18
    feet = (
        centre + np.linspace(-span / 2, span / 2, ceil(span / 2) + 1)[:, None] * across
    )
    pads = (
        feet[:, None, :]
        + np.array([-SKID_HALF_M, 0, SKID_HALF_M])[None, :, None] * along
    )
    heights = ground(
        np.vstack((shapely.get_coordinates(band)[:4], pads.reshape(-1, 2)))
    )
    if not np.isfinite(heights).all():
        return None
    return band, np.dstack((pads, heights[4:].reshape(pads.shape[:2]))), along


def draw_barrier(meshes, pads, along):
    heading = np.r_[along, 0]
    transverse = np.r_[along[::-1] * [-1, 1], 0]
    feet = pads[:, 1]
    for start, foot, end in pads:
        skid = np.array([0, 0, 0.045])
        rectangular_member(
            meshes, start + skid, end + skid, transverse, 0.18, 0.09, "painted iron"
        )
        rectangular_member(
            meshes,
            foot + skid,
            foot + [0, 0, 0.96],
            heading,
            0.06,
            0.06,
            "painted iron",
        )
    for a, b in pairwise(feet):
        count = max(2, ceil(np.linalg.norm(b - a) / 0.30))
        segments = np.linspace(a, b, count + 1)
        for rise in (0.42, 0.84):
            for index, (start, end) in enumerate(pairwise(segments)):
                offset = [0, 0, rise]
                rectangular_member(
                    meshes,
                    start + offset,
                    end + offset,
                    heading,
                    0.06,
                    0.18,
                    PANEL_MATERIALS[index % 2],
                )


def draw_construction_closures(meshes, graph, project, extent, transport):
    entries = [
        (line, width)
        for line, width in closed_road_entries(graph, project)
        if extent.covers(shapely.get_point(line, 0))
    ]
    if not entries:
        return
    roads = [
        indexed_surface_elevations(meshes[name])
        for name in CARRIAGEWAY_MATERIALS
        if name in meshes
    ]
    if not roads:
        return
    paths = shapely.STRtree(
        [
            route_area(geometry, width)
            for geometry, tags in transport
            if route_class(tags) == "path"
            and (width := at_grade_width(tags)) is not None
            and geometry.intersects(extent)
        ]
    )

    def ground(points):
        return np.maximum.reduce([height(points) for height in roads])

    occupied = shapely.Polygon()
    for line, width in entries:
        for station in (2.0, 3.5, 5.0):
            if station + SKID_HALF_M >= line.length:
                break
            if site := barrier_site(
                line, width, station, extent, paths, occupied, ground
            ):
                band, pads, along = site
                draw_barrier(meshes, pads, along)
                occupied = occupied.union(band)
                break
