"""Fit mapped at-grade fords to the banks and an independent water level."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    at_grade_width,
    carriageway_material,
    partition_triangles,
    path_material,
    route_area,
)
from outshine.water.water_surface import WaterBody

from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import HeightBudget, fit_surface_heights
from .passage_pavement import MAXIMUM_GRADE
from .road_bridge_terrain import BRIDGEHEAD_CROSSFALL, BRIDGEHEAD_SOIL_GRADE
from .road_grades import GRADE_LIMITS
from .route_tiles import geography

FORD_DEPTH_M = 0.18
BANK_TRANSITION_M = 8.0
CONTACT_TOLERANCE_M = 2e-6


@dataclass(frozen=True, slots=True)
class Ford:
    axis: shapely.LineString
    ground: BridgeJunction
    submerged_pavement: shapely.Geometry
    material: str
    body: WaterBody


def _route_lines(source):
    graph = getattr(source, "transport_graph", None)
    if graph is not None:
        for path in graph.paths:
            tags = dict(path.attributes.tags)
            if at_grade_width(tags) is None or len(path.nodes) < 2:
                continue
            lon, lat = np.asarray([geography(node.point) for node in path.nodes]).T
            yield shapely.LineString(source.metric(lon, lat)), tags
        return
    for layer, geometry, tags in source.features:
        if layer == "transportation":
            yield geometry, tags


def _mapped_routes(source):
    marked, approaches = defaultdict(list), defaultdict(list)
    for geometry, tags in _route_lines(source):
        if (width := at_grade_width(tags)) is None:
            continue
        lines = [
            part
            for part in shapely.get_parts(geometry)
            if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
        ]
        walking = tags["class"] == "path"
        if tags.get("brunnel") == "ford":
            material = path_material(tags) if walking else carriageway_material(tags)
            grade = MAXIMUM_GRADE if walking else GRADE_LIMITS[tags["class"]]
            marked[walking, width, material, grade].extend(lines)
        else:
            approaches[walking].extend(lines)
    return marked, {mode: shapely.STRtree(lines) for mode, lines in approaches.items()}


def _connected_axis(axis, index):
    if index is None:
        return axis
    tails = []
    for port in shapely.points([axis.coords[0], axis.coords[-1]]):
        neighbours = index.geometries[
            index.query(port, "dwithin", distance=CONTACT_TOLERANCE_M)
        ]
        paths = {}
        for path in neighbours:
            starts = port.distance(shapely.Point(path.coords[0])) <= CONTACT_TOLERANCE_M
            ends = port.distance(shapely.Point(path.coords[-1])) <= CONTACT_TOLERANCE_M
            if not (starts or ends):
                continue
            tail = path if starts else shapely.reverse(path)
            tail = substring(tail, 0, BANK_TRANSITION_M)
            if tail.length <= CONTACT_TOLERANCE_M:
                continue
            snapped = shapely.LineString([port.coords[0], *list(tail.coords)[1:]])
            paths[shapely.normalize(snapped)] = snapped
        if len(paths) == 1:
            tails.extend(paths.values())
    return shapely.line_merge(shapely.MultiLineString([axis, *tails]))


def _grade_frames(axis, centres, road, grade):
    frames = np.repeat((np.eye(2) / BRIDGEHEAD_SOIL_GRADE)[None], len(centres), axis=0)
    points = shapely.points(centres[road])
    distance = shapely.line_locate_point(axis, points)
    start = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, np.maximum(0, distance - 1))
    )
    stop = shapely.get_coordinates(shapely.line_interpolate_point(axis, distance + 1))
    forward = stop - start
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    sideways = forward[:, ::-1] * [-1, 1]
    frames[road] = np.stack((forward / grade, sideways / BRIDGEHEAD_CROSSFALL), axis=1)
    return frames


def _fit_ford(source, axis, paving, footprint, body, ground, grade):
    wet = footprint.intersection(body.footprint)
    raw = patch_mesh(
        footprint,
        ground.heights,
        ground.lattice_origin,
        1.2,
        breaks=(wet.boundary, paving.boundary),
    )
    xy, faces = raw.vertices[:, :2], raw.triangles
    points = shapely.points(xy)
    inside = shapely.dwithin(points, wet, CONTACT_TOLERANCE_M)
    pins = shapely.dwithin(points, footprint.boundary, CONTACT_TOLERANCE_M) & ~inside
    if not all(
        np.any(pins & shapely.dwithin(points, end, BANK_TRANSITION_M / 2))
        for end in shapely.get_parts(axis.boundary)
    ):
        return None
    lane = shapely.dwithin(points, paving, CONTACT_TOLERANCE_M)
    wet_lane = np.flatnonzero(inside & lane)
    if not len(wet_lane):
        return None
    level = body.heights(source, xy[wet_lane])
    heights = raw.vertices[:, 2].copy()
    lower = level - FORD_DEPTH_M
    upper = np.maximum(heights[wet_lane], level + grade * BANK_TRANSITION_M)
    ranges = dict(zip(wet_lane, zip(lower, upper, strict=True), strict=True))
    heights[wet_lane] = np.maximum(heights[wet_lane], lower)
    prescribed = dict(zip(np.flatnonzero(pins), heights[pins], strict=True))
    centres = xy[faces].mean(axis=1)
    road = shapely.intersects_xy(paving, *centres.T)
    return fit_surface_heights(
        Mesh(np.c_[xy, heights], faces),
        _grade_frames(axis, centres, road, grade),
        fixed=prescribed,
        ranges=ranges,
        area_weighted=True,
        budget=HeightBudget(time_limit_s=4.0),
    ).mesh


def fit_fords(source, extent, bodies, ground, occupied):
    if not bodies:
        return
    marked, approaches = _mapped_routes(source)
    for (walking, width, material, grade), lines in marked.items():
        merged = shapely.line_merge(shapely.union_all(lines))
        for axis in shapely.get_parts(merged):
            candidates = [
                body
                for body in bodies
                if body.footprint.intersection(axis).length > 0.05
            ]
            if len(candidates) != 1:
                continue
            profile = _connected_axis(axis, approaches.get(walking))
            if profile.geom_type != "LineString":
                continue
            paving = route_area(profile, width)
            footprint = route_area(profile, width * (10 / 3))
            if (
                not extent.covers(footprint)
                or footprint.intersection(occupied).area > 1e-7
            ):
                continue
            body = candidates[0]
            mesh = _fit_ford(source, profile, paving, footprint, body, ground, grade)
            if mesh is not None:
                yield Ford(
                    axis,
                    BridgeJunction(footprint, mesh),
                    paving.intersection(body.footprint),
                    material,
                    body,
                )
                occupied = occupied.union(footprint)


def submerged_ford_surfaces(ford):
    mesh = ford.ground.mesh
    for name, vertices, faces in partition_triangles(
        mesh.vertices,
        mesh.triangles,
        np.zeros(len(mesh.triangles), dtype=int),
        {0: "bank", 1: ford.material},
        {1: ford.submerged_pavement},
    ):
        if name == ford.material and len(faces):
            yield name, vertices, faces
