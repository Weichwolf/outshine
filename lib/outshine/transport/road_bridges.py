"""Construct road bridges from connected elevated centerlines."""

from dataclasses import dataclass
from functools import cached_property
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, diags, eye, hstack, vstack

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    indexed_surface_elevations,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import terrain_height

from .bridge_passages import GRADE_CHANGE_PER_M, route_sections
from .bridges import slab
from .horizontal import plan_horizontal_axis
from .passage_pavement import (
    GroundSections,
    pavement_ground_overlay,
    profile_triangles,
    sample_profile,
)
from .road_grades import GRADE_LIMITS
from .surface import close_surface
from .tram_routes import TRAM_BED_WIDTH_M
from .viaducts import LOWER_CLEARANCE, SLAB_DEPTH

APPROACH_SLOPE_SAMPLE_M = 2.0


@dataclass(frozen=True)
class RoadBridge:
    footprint: shapely.Polygon
    lower_routes: shapely.Geometry
    pier_exclusions: shapely.Geometry
    outline_layer: int
    carriageways: frozenset
    top: Mesh
    width: float
    station: np.ndarray
    sections: np.ndarray
    deck_range: slice

    @cached_property
    def _elevations(self):
        return indexed_surface_elevations((self.top.vertices, self.top.triangles))

    def height(self, xy):
        xy = np.asarray(xy)
        return self._elevations(xy.reshape(-1, 2)).reshape(xy.shape[:-1])


def _carriageway_width(tags):
    kind = tags["class"]
    width = ROAD_WIDTH[kind]
    if kind in {"primary", "secondary", "tertiary", "minor"} or tags.get("ramp"):
        lanes = str(tags.get("lanes", ""))
        if lanes.isdecimal() and int(lanes) > 0:
            return width * (int(lanes) / 2)
        if tags.get("oneway") in (1, -1, "yes", "1", "-1"):
            return width / 2
    return width


def _sections(line, width):
    settings = {
        "model": "circle",
        "radius_m": 22.0,
        "error_m": 0.035,
        "end_guard_m": 2.0,
        "maximum_shift_m": width / 2,
    }
    for radius in (22.0, 16.0, 10.0):
        try:
            axis, _ = plan_horizontal_axis(
                np.asarray(line.coords), settings | {"radius_m": radius}
            )
        except ValueError:
            continue
        result = route_sections(shapely.LineString(axis), width, keep_knots=False)
        if result is not None:
            return result
    return None


class BridgeGround:
    def __init__(self, source, vertices, quads):
        self.source = source
        self.vertices = vertices
        self.extent = shapely.box(*vertices[0, :2], *vertices[-1, :2])
        self.index = shapely.STRtree(
            shapely.polygons(vertices[terrain_triangles(quads), :2])
        )
        self.sections = GroundSections(vertices, quads, self.height, ())

    def height(self, points):
        local = shapely.intersects_xy(self.extent, points[:, 0], points[:, 1])
        heights = np.empty(len(points))
        if local.any():
            heights[local] = terrain_height(self.vertices, points[local])
        if not local.all():
            heights[~local] = self.source.height(points[~local])
        return heights

    def maximum(self, area):
        indices = self.index.query(area, "intersects")
        overlay = shapely.intersection(self.index.geometries[indices], area)
        outside = area.difference(self.extent)
        points = shapely.get_coordinates(
            np.r_[overlay, shapely.segmentize(outside, 1.75)]
        )
        return float(self.height(points).max(initial=-np.inf))

    def deck_floor(self, pavement, station):
        # Both surfaces are affine over each overlap polygon.
        road, _, points, weights = pavement_ground_overlay(pavement, self.index)
        sections = pavement.sections[road]
        along = (station[sections] * weights).sum(axis=1)
        margin = 0.035 * np.clip(np.minimum(along, station[-1] - along) / 5, 0, 1)
        offsets = (pavement.offsets[road] * weights).sum(axis=1)
        floor = self.height(points) + margin - offsets
        owners = np.broadcast_to(np.arange(len(road))[:, None], sections.shape)
        rows = csr_matrix(
            (weights.ravel(), (owners.ravel(), sections.ravel())),
            shape=(len(road), len(station)),
        )
        return rows, floor


def _lower_routes(footprint, mouths, approaches, features):
    for axis, tags in features:
        kind = tags.get("class")
        if kind in ROAD_WIDTH:
            width = _carriageway_width(tags)
        elif kind in {"rail", "transit"}:
            width = 2 * TRAM_BED_WIDTH_M
        else:
            continue
        if not shapely.dwithin(footprint, axis, width / 2):
            continue
        overlap = route_area(axis, width).intersection(footprint)
        for mouth, approach in zip(mouths, approaches, strict=True):
            if kind in ROAD_WIDTH and axis.distance(mouth) < 1e-6:
                overlap = overlap.difference(approach.buffer(width))
        if overlap.area > 0:
            support_width = max(width, ROAD_WIDTH.get(kind, width))
            yield (
                overlap,
                LOWER_CLEARANCE.get(kind, 4.8),
                route_area(axis, support_width),
            )


def _floor(cells, lower, ground, offsets):
    index = shapely.STRtree(cells)
    floors = np.full(len(cells) + 1, -np.inf)
    for area, clearance, _ in lower:
        for panel in index.query(area, "intersects"):
            required = (
                ground.maximum(area.intersection(cells[panel]))
                + clearance
                + SLAB_DEPTH
                + 0.15
            )
            rows = slice(panel, panel + 2)
            floors[rows] = np.maximum(floors[rows], required - offsets[rows])
    return floors


def _solve(guide, pavement, minimum, ground_floor, grade, end_grade):
    prior = pavement.prior
    count = len(prior)
    if count < 3 or prior[0] < minimum[0] or prior[-1] < minimum[-1]:
        return None
    distance = np.diff(guide.station)
    slope = diags(
        (-1 / distance, 1 / distance), (0, 1), shape=(count - 1, count)
    ).tocsr()
    curvature = slope[1:] - slope[:-1]
    panel, gain, bias = pavement.longitudinal_grade_terms(guide)
    road = diags(
        (-np.ones(count - 1), np.ones(count - 1)), (0, 1), shape=slope.shape
    ).tocsr()
    gradient = road[panel].multiply(gain[:, None])
    smooth = GRADE_CHANGE_PER_M * (distance[:-1] + distance[1:]) / 2
    unit = eye(count, format="csr")
    bends = eye(count - 2, format="csr")
    floor, surface = ground_floor
    portal_slope = slope[[0, -1]]
    portal_bend = GRADE_CHANGE_PER_M * (distance[[0, -1]] + APPROACH_SLOPE_SAMPLE_M)

    def relief(matrix):
        return hstack((matrix, csr_matrix((matrix.shape[0], 2 * count - 2))))

    matrix = vstack(
        (
            hstack((unit, -unit, csr_matrix((count, count - 2)))),
            hstack((-unit, -unit, csr_matrix((count, count - 2)))),
            relief(gradient),
            relief(-gradient),
            relief(curvature),
            relief(-curvature),
            relief(portal_slope),
            relief(-portal_slope),
            relief(-floor),
            hstack((curvature, csr_matrix((count - 2, count)), -bends)),
            hstack((-curvature, csr_matrix((count - 2, count)), -bends)),
        ),
        format="csc",
    )
    bound = np.r_[
        prior,
        -prior,
        grade - bias,
        grade + bias,
        smooth,
        smooth,
        end_grade + portal_bend,
        -end_grade + portal_bend,
        -surface,
        np.zeros(2 * (count - 2)),
    ]
    limits = [(height if np.isfinite(height) else None, None) for height in minimum]
    limits[0] = (prior[0], prior[0])
    limits[-1] = (prior[-1], prior[-1])
    fit = linprog(
        np.r_[np.zeros(count), np.full(count, 1 / count), np.full(count - 2, 24.0)],
        A_ub=matrix,
        b_ub=bound,
        bounds=limits + [(0, None)] * (2 * count - 2),
        method="highs",
        options={"time_limit": 2.0},
    )
    return fit.x[:count] if fit.success else None


def _fit(line, tags, keys, leads, features, occupied, ground, claimed):
    width = _carriageway_width(tags)
    mouths, leads = np.asarray(keys), np.asarray(leads)
    vectors = leads - mouths
    lengths = np.linalg.norm(vectors, axis=1)
    direction = vectors / lengths[:, None]
    reach = np.minimum(18.0, lengths / 2)
    anchors = mouths + reach[:, None] * direction
    extensions = [
        shapely.LineString(pair) for pair in zip(mouths, anchors, strict=True)
    ]
    extended = shapely.LineString(np.vstack((anchors[0], line.coords, anchors[1])))
    prepared = _sections(extended, width)
    if prepared is None:
        return None
    station, sections, cells, footprint = prepared
    if footprint.intersection(occupied).area > 1e-7:
        return None
    lower = tuple(
        _lower_routes(footprint, shapely.points(mouths), extensions, features)
    )
    if not lower:
        return None
    guide = SimpleNamespace(station=station, sections=sections, stair_contacts=())
    try:
        pavement = sample_profile(guide, ground.sections)
        low, _ = pavement.offset_bounds()
        minimum = _floor(cells, lower, ground, low)
        floor = ground.deck_floor(pavement, station)
        tangent = np.minimum(APPROACH_SLOPE_SAMPLE_M, lengths - reach)
        beside = anchors + tangent[:, None] * direction
        end_grade = (ground.height(beside) - ground.height(anchors)) / tangent * [-1, 1]
    except ValueError:
        return None
    height = _solve(
        guide, pavement, minimum, floor, GRADE_LIMITS[tags["class"]], end_grade
    )
    if height is None:
        return None
    top = Mesh(
        np.c_[pavement.points, height[pavement.sections] + pavement.offsets],
        pavement.triangles[:, ::-1],
    )
    centre = sections.mean(axis=1)
    start, finish = np.argmin(
        np.linalg.norm(centre[None, :, :] - mouths[:, None, :], axis=2), axis=1
    )
    return RoadBridge(
        footprint,
        shapely.union_all([area for area, _, _ in lower]),
        shapely.union_all([area for _, _, area in lower]),
        tags["layer"],
        claimed,
        top,
        width,
        station,
        sections,
        slice(start, finish + 1),
    )


def plan_road_bridges(source, vertices, quads, occupied, claimed):
    candidates = [
        (line, tags)
        for layer, line, tags in source.features
        if layer == "transportation"
        and tags.get("brunnel") == "bridge"
        and tags.get("layer", 0) > 0
        and tags.get("class") in GRADE_LIMITS
        and line.geom_type == "LineString"
        and id(line) not in claimed
    ]
    if not candidates:
        return ()
    contacts, context = getattr(source, "road_bridge_context", ({}, ()))
    if not contacts:
        return ()
    ground = None
    bridges = []
    for line, tags in candidates:
        keys = tuple(map(tuple, np.round(np.asarray(line.coords)[[0, -1]], 6)))
        approaches = tuple(contacts.get((tags["layer"], key)) for key in keys)
        if all(approach is not None for approach in approaches):
            if ground is None:
                ground = BridgeGround(source, vertices, quads)
            bridge = _fit(
                line,
                tags,
                keys,
                tuple(approach.points[1] for approach in approaches),
                context,
                occupied,
                ground,
                frozenset({id(line)}),
            )
            if bridge is not None:
                bridges.append(bridge)
                occupied = occupied.union(bridge.footprint)
    return tuple(bridges)


def draw_road_bridge(meshes, bridge, height, extent):
    body = close_surface(bridge.top, SLAB_DEPTH)
    count = len(bridge.top.triangles)
    meshes.add("road", body.vertices, body.triangles[:count])
    meshes.add("bridge deck", body.vertices, body.triangles[count:])
    grid = bridge.top.vertices.reshape(len(bridge.station), -1, 3)[bridge.deck_range]
    for side in (0, 1):
        rows = grid if side == 0 else grid[:, ::-1]
        stations = rows[:, 0]
        frac = min(0.18 / bridge.width, 0.2)
        distance = np.linalg.norm(rows[:, :, :2] - stations[:, None, :2], axis=2)
        inner_z = [
            np.interp(frac * total[-1], total, row[:, 2])
            for total, row in zip(distance, rows, strict=True)
        ]
        inner = stations + (rows[:, -1] - stations) * frac
        inner[:, 2] = inner_z
        vertices = np.stack((stations, inner), axis=1).reshape(-1, 3)
        vertices[:, 2] += 0.95
        faces = profile_triangles(len(stations), width=2)
        rail = close_surface(Mesh(vertices, faces if side else faces[:, ::-1]), 0.95)
        meshes.add("bridge deck", rail.vertices, rail.triangles)
    for mark in np.arange(24.0, bridge.station[-1] - 12.0, 24.0):
        index = int(np.searchsorted(bridge.station, mark))
        xy = bridge.sections[index].mean(axis=0)
        post = shapely.Point(xy).buffer(0.65, quad_segs=2)
        if (
            not extent.covers(post)
            or bridge.pier_exclusions.intersects(post)
            or not bridge.footprint.covers(post)
        ):
            continue
        underside = bridge.height(xy[None, :])[0] - SLAB_DEPTH
        depth = underside - float(height(xy[None, :])[0])
        if depth > 0.05:
            slab(
                meshes,
                "bridge deck",
                post,
                lambda xy, top=underside: np.full(len(xy), top),
                depth + 0.05,
            )
