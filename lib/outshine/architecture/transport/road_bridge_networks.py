"""Fit connected carriageways and road junctions on a shared bridge surface."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cached_property, partial
from itertools import chain
from time import monotonic
from types import SimpleNamespace
from typing import TYPE_CHECKING, NamedTuple

import clarabel
import numpy as np
import shapely
from scipy.sparse import csc_matrix, diags, triu, vstack

from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.construction import default_surface
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import vertical_faces
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    at_grade_width,
    carriageway_material,
    ground_route_parts,
    indexed_surface_elevations,
    route_area,
    terrain_triangles,
)

from .bridge_alley_access import close_alley_mouth
from .bridge_approaches import (
    DESIGN_TIE_IN_M,
    bridge_approach_sets,
    bridge_contact_kind,
    extend_carriageway,
    mapped_bridge_fork_courses,
    mapped_relay_approaches,
    road_tie_edge,
    road_tie_in,
)
from .bridge_deck_links import bridge_deck_links
from .bridge_ground_crossings import ground_crossings, ordinary_crosswalk
from .bridge_junctions import patch_mesh
from .bridge_lane_alignment import separate_bridge_lane
from .bridge_lane_layout import bridge_link_paint, network_lane_paint
from .bridge_passages import GRADE_CHANGE_PER_M
from .bridge_seats import BridgeSeat, bridge_seats_at_anchors
from .bridge_walk_relocation import RelocatedWalk, relocate_walk
from .bridge_walk_sharing import MAXIMUM_DETOUR_M, share_walk_crossing
from .bridges import draw_pier, slab
from .ground_road_transfers import GroundRoadTransfers, approach_evidence
from .heights import (
    _face_gradients,
    _gradient_matrix,
    _gradient_weights,
    fit_height_adjustment,
    pack_height_constraints,
    surface_bends,
)
from .paired_road_bridges import paired_road_bridges
from .parking_decks import PARKING_SERVICE, parking_bay_lines, parking_deck_layouts
from .passage_pavement import MAXIMUM_GRADE, triangle_weights
from .pavement_paint import draw_projected_paint
from .rail_foundations import RailFoundationIndex
from .rail_hardware import RAIL_TOP_ABOVE_BED
from .rail_parameters import BALLAST_DEPTH
from .road_bridge_bents import RoadBridgeBent, draw_road_bridge_bents
from .road_bridge_components import contextual_bridge_roads
from .road_bridge_coupling import (
    TERRAIN_BLEND_M,
    fit_coupled_bridgeheads,
    fit_coupled_side_road,
)
from .road_bridge_ground_forks import (
    RoadBridgeGroundApproaches,
    road_bridge_ground_forks,
)
from .road_bridge_piers import RoadBridgePier, draw_road_bridge_piers
from .road_bridge_rail import fits_under_road_decks
from .road_bridge_terrain import (
    BRIDGEHEAD_CROSSFALL,
    SideRoadReservations,
    fit_bridgeheads,
    fit_side_road_aprons,
)
from .road_bridge_trams import (
    RoadBridgeTram,
    draw_road_bridge_trams,
    lower_routes_without_carried_trams,
    road_bridge_trams,
)
from .road_bridges import (
    APPROACH_SLOPE_SAMPLE_M,
    BridgeGround,
    LowerRouteIndex,
    _clearance_width,
    _lower_routes,
    lower_route_reservations,
    unresolved_road_crossings,
)
from .road_grades import GRADE_BUDGET, GRADE_LIMITS, carriageway_width, fit_road_grades
from .road_landing_grades import landing_grade_candidates, smooth_landing_shoulders
from .road_landing_profiles import fit_landing_profiles, parent_join_curvature
from .route_class import route_directions
from .route_graph import NON_PUBLIC
from .shared_carriageway_decks import (
    BridgeLayout,
    extended_bridgehead_reaches,
    shared_bridgeheads,
    shared_carriageway_deck,
)
from .side_road_spans import plan_side_road_spans
from .stepped_walk_cuts import SteppedWalkCut, fit_stepped_walk_cut
from .surface import _sorted_boundary, close_surface, slab_for_rendering
from .tram_bridge_ties import tram_bridge_ties
from .tram_grades import TRAM_CROSSLEVEL_M
from .tram_rails import RAIL_HEAD_SPACING_M
from .tram_routes import TRAM_BED_WIDTH_M, TRAM_GRADE_LIMIT, tram_network
from .viaducts import LOWER_CLEARANCE, SLAB_DEPTH

if TYPE_CHECKING:
    from .road_through_truss import RoadThroughTruss

PORTAL_GRADING_REACH_M = 16.0
CROSSFALL_TRANSITION_M = 18.0
BRIDGE_CROSSFALL = 0.045
CHANNEL_CLEARANCE_M = 5.0
BRIDGE_CLEARANCE_MARGIN_M = 0.15
ROAD_DECK_GUARD_WIDTH_M = 0.15
CONTACT_TOLERANCE_M = 2e-6
BRIDGEHEAD_TIE_ADJUSTMENT_M = 0.65
SMOOTHING_LENGTH_M = 12.0
BRIDGE_SURFACE_TIME_LIMIT_S = 5.0
EDGE_PAINT_WIDTH_M = 0.12
EDGE_PAINT_INSET_M = 3 * EDGE_PAINT_WIDTH_M
MARKED_ROAD_CLASSES = frozenset({"motorway", "trunk", "primary"})


class _BridgeInput(NamedTuple):
    layer: int
    carried: frozenset
    outline: shapely.Geometry | None
    layout: BridgeLayout
    elevated: shapely.Geometry
    parking_cells: tuple
    inferred_connections: tuple
    paths: tuple
    ground_approaches: RoadBridgeGroundApproaches | None = None
    through_approaches: dict | None = None


@dataclass(frozen=True)
class RoadBridgeNetwork:
    footprint: shapely.Geometry
    lower_routes: shapely.Geometry
    pier_exclusions: shapely.Geometry
    outline_layer: int
    carriageways: frozenset
    outline: shapely.Geometry | None
    top: Mesh
    solid: Mesh
    ground_anchors: tuple
    axes: tuple
    parking_cells: tuple = ()
    inferred_connections: tuple = ()
    aprons: tuple = ()
    road_material: str = "road"
    edge_markings: bool = False
    lane_dividers: shapely.Geometry | None = None
    ground_paint: shapely.Geometry | None = None
    retaining_edges: tuple[np.ndarray, np.ndarray] | None = None
    ground_pavement: shapely.Geometry | None = None
    piers: tuple[RoadBridgePier, ...] | None = None
    ground_replacements: tuple[GroundRouteReplacement, ...] = ()
    ground_seats: tuple[BridgeSeat, ...] = ()
    road_widths: tuple[tuple[shapely.LineString, float], ...] = ()
    ground_seams: tuple[shapely.LineString, ...] = ()
    tram_tracks: tuple[RoadBridgeTram, ...] = ()
    relocated_walks: tuple[RelocatedWalk, ...] = ()
    stepped_walks: tuple[SteppedWalkCut, ...] = ()
    bents: tuple[RoadBridgeBent, ...] = ()
    relocated_piers: tuple[RoadBridgePier, ...] = ()
    through_trusses: tuple["RoadThroughTruss", ...] = ()
    deck_seams: tuple[shapely.LineString, ...] = ()

    @property
    def pavement_contacts(self):
        return (*self.ground_anchors, *self.deck_seams)

    @cached_property
    def _elevations(self):
        return indexed_surface_elevations((self.top.vertices, self.top.triangles))

    def height(self, points):
        points = np.asarray(points)
        return self._elevations(points.reshape(-1, 2)).reshape(points.shape[:-1])

    def soffit(self, points):
        return self.height(points) - SLAB_DEPTH

    @cached_property
    def soffit_triangles(self):
        triangles = self.top.vertices[self.top.triangles]
        triangles[..., 2] -= SLAB_DEPTH
        return triangles

    @cached_property
    def bent_columns(self):
        return tuple(pier for bent in self.bents for pier in bent.columns)

    @cached_property
    def relocated_columns(self):
        return (*self.bent_columns, *self.relocated_piers)

    @cached_property
    def supports(self):
        columns = tuple(
            (pier.footprint.centroid, pier.footprint) for pier in self.relocated_columns
        )
        if self.piers is not None:
            return columns + tuple(
                (pier.footprint.centroid, pier.footprint) for pier in self.piers
            )
        seats = shapely.union_all([seat.footprint for seat in self.ground_seats])
        return columns + tuple(_pier_candidates(self, self.footprint, seats))

    @cached_property
    def lower_reservation(self):
        blocked = self.footprint.difference(self.lower_routes, grid_size=1e-6)
        return shapely.union_all([blocked, *(pier for _, pier in self.supports)])

    @cached_property
    def earthworks(self):
        pads = shapely.union_all(
            shapely.buffer(self.ground_anchors, PORTAL_GRADING_REACH_M)
        )
        if self.ground_pavement is not None:
            pads = pads.union(self.ground_pavement)
        return self.footprint.intersection(pads).difference(self.lower_routes)


def _layout(
    carriageways,
    layer,
    approaches,
    *,
    tie_reaches=None,
    allow_through=False,
    forks=None,
):
    physical = all(bridge_contact_kind(tags) != "motor" for _, tags in carriageways)
    incidence = defaultdict(list)
    for road in carriageways:
        line, tags = road
        directions = route_directions(tags)
        forward, backward = 1 in directions, -1 in directions
        first, next_point, last, previous = np.round(
            np.asarray(line.coords)[[0, 1, -1, -2]], 6
        )
        for terminal, (point, neighbor) in enumerate(
            ((first, next_point), (last, previous))
        ):
            inbound, outbound = (backward, forward) if terminal else (forward, backward)
            incidence[tuple(point)].append(
                (id(line), terminal, inbound, outbound, tuple(neighbor))
            )
    if not (physical or allow_through) and not any(
        len(arms) == 3 for arms in incidence.values()
    ):
        return None

    links = {}
    axes, limits, areas = [], [], []
    anchors, mouths, extensions = [], [], []
    switches = []

    def add_ground_arm(axis, width, grade):
        tail = road_tie_in(axis, width, DESIGN_TIE_IN_M)
        if tail is None:
            return False
        axes.append(tail)
        limits.append(grade)
        areas.append(route_area(tail, width))
        anchors.append(road_tie_edge(tail, width))
        mouths.append(shapely.Point(axis.coords[0]))
        extensions.append(tail)
        return True

    for point, arms in incidence.items():
        approach = approaches.get((layer, point))
        if len(arms) > 1:
            if len(arms) > 3:
                return None
            if len(arms) == 2 and approach is not None and approach.bridge_spokes:
                if (
                    {arm[4] for arm in arms} != set(approach.bridge_spokes)
                    or {(arm[2], arm[3]) for arm in arms}
                    != {(approach.entry, approach.exit)}
                    or (road := approach.road) is None
                    or not add_ground_arm(road.axis, road.width, road.grade)
                ):
                    return None
                switches.append(shapely.Point(point))
                continue
            inbound = sum(arm[2] for arm in arms)
            outbound = sum(arm[3] for arm in arms)
            if any(
                (enter and outbound == leave) or (leave and inbound == enter)
                for _, _, enter, leave, _ in arms
            ):
                return None
            if len(arms) == 3:
                switches.append(shapely.Point(point))
            continue
        way, index, enters, leaves, _ = arms[0]
        fork = forks.get((layer, point)) if forks else None
        if approach is None and fork is not None:
            leaves_bridge, branches = fork
            if (enters, leaves) != (not leaves_bridge, leaves_bridge):
                return None
            switches.append(shapely.Point(point))
            for axis, tags in branches:
                if not add_ground_arm(
                    axis, carriageway_width(tags), GRADE_LIMITS[tags["class"]]
                ):
                    return None
            continue
        if (
            approach is None
            or (enters and not approach.entry)
            or (leaves and not approach.exit)
        ):
            return None
        links[way, index] = approach

    for line, tags in carriageways:
        width = carriageway_width(tags)
        extended = extend_carriageway(
            line,
            width,
            [links.get((id(line), end)) for end in (0, 1)],
            tie_reaches=tie_reaches,
        )
        if extended is None:
            return None
        axis, cuts, portals, ties = extended
        anchors.extend(cuts)
        mouths.extend(portals)
        extensions.extend(ties)
        axes.append(axis)
        limits.append(GRADE_LIMITS[tags["class"]])
        areas.append(route_area(axis, width))
    if len(anchors) < (2 if physical or allow_through else 3):
        return None
    footprint = shapely.union_all(areas, grid_size=1e-6)
    merge_zones = shapely.union_all(shapely.buffer(switches, 12.0))
    eased = footprint.buffer(1.25).buffer(-1.25).intersection(merge_zones)
    footprint = footprint.union(eased, grid_size=1e-6)
    boundary = footprint.boundary.buffer(5e-6)
    if any(anchor.difference(boundary).length > 1e-4 for anchor in anchors):
        return None
    return BridgeLayout(
        footprint,
        tuple(axes),
        np.asarray(limits),
        tuple(anchors),
        mouths,
        extensions,
    )


def _contact_matrix(xy, faces, face, points):
    owners = faces[face]
    weights = triangle_weights(xy[owners], points)
    return csc_matrix(
        (weights.ravel(), (np.repeat(np.arange(len(face)), 3), owners.ravel())),
        shape=(len(face), len(xy)),
    )


def _patch_contacts(index, xy, faces, area):
    face = index.query(area, "intersects")
    points, owner = shapely.get_coordinates(
        shapely.intersection(index.geometries[face], area), return_index=True
    )
    return points, _contact_matrix(xy, faces, face[owner], points)


def _floor_constraints(
    surface,
    ground,
    anchors,
    lower,
    water,
    source,
    slab_depth,
    clearance_floors,
    *,
    clearance_ceilings=(),
    terrain_relief_m=0.0,
    terrain_relief_area=None,
):
    xy, faces = surface.vertices[:, :2], surface.triangles
    panels = shapely.polygons(xy[faces])
    index = shapely.STRtree(panels)
    floor, base = ground.index.query(panels, "intersects")
    ground_overlay = shapely.intersection(panels[floor], ground.index.geometries[base])
    points, owner = shapely.get_coordinates(ground_overlay, return_index=True)
    allowance = 0.0
    if not anchors.is_empty:
        reach = shapely.distance(shapely.points(points), anchors)
        allowance = 0.105 * np.clip(1 - reach / PORTAL_GRADING_REACH_M, 0, 1)
    systems = [_contact_matrix(xy, faces, floor[owner], points)]
    relief = terrain_relief_m
    if terrain_relief_area is not None:
        relief *= shapely.intersects_xy(terrain_relief_area, *points.T)
    thresholds = [ground.height(points) + 0.025 - allowance - relief]
    prior = surface.vertices[:, 2].copy()
    for body, area in water:
        probes, equations = _patch_contacts(index, xy, faces, area)
        water_z = body.heights(source, probes)
        systems.append(equations)
        thresholds.append(water_z + CHANNEL_CLEARANCE_M + slab_depth)
        distance = shapely.distance(shapely.points(xy), area)
        span = float(np.median(water_z)) + CHANNEL_CLEARANCE_M + slab_depth + 3.1
        prior = np.maximum(prior, span - 0.055 * distance)
    ground_index = shapely.STRtree(ground_overlay) if lower else None
    for area, clearance, _ in lower:
        probes, equations = _patch_contacts(index, xy, faces, area)
        contacts = ground_index.query(area, "intersects")
        breaks, owner = shapely.get_coordinates(
            shapely.intersection(ground_overlay[contacts], area), return_index=True
        )
        systems.extend(
            (equations, _contact_matrix(xy, faces, floor[contacts[owner]], breaks))
        )
        thresholds.append(
            ground.height(np.concatenate((probes, breaks)))
            + clearance
            + slab_depth
            + BRIDGE_CLEARANCE_MARGIN_M
        )
    extent = shapely.box(*np.r_[xy.min(axis=0), xy.max(axis=0)])
    for contacts, sign, depth in (
        (clearance_floors, 1, slab_depth),
        (clearance_ceilings, -1, 0.0),
    ):
        for other, area, clearance in contacts:
            if not area.intersects(extent):
                continue
            probes, own, opposite = surface_overlay(surface, other, area)
            if len(probes):
                systems.append(sign * _contact_matrix(xy, faces, own, probes))
                thresholds.append(
                    sign * face_height(other, opposite, probes) + clearance + depth
                )
    return panels, prior, vstack(systems, format="csc"), np.concatenate(thresholds)


def _contact_crossfall(standard, points, contacts):
    reach = shapely.distance(points, contacts)
    blend = np.clip(1 - reach / CROSSFALL_TRANSITION_M, 0, 1)
    return standard + (BRIDGEHEAD_CROSSFALL - standard) * blend


def _grade_limits(xy, faces, centres, axes, road_limits, anchors, coefficients):
    routes = np.asarray(axes, dtype=object)
    index = shapely.STRtree(routes)
    points = shapely.points(centres)
    best = index.nearest(points)
    lines = routes[best]
    along = shapely.line_locate_point(lines, points)
    before = shapely.get_coordinates(
        shapely.line_interpolate_point(lines, np.maximum(0, along - 1))
    )
    after = shapely.get_coordinates(shapely.line_interpolate_point(lines, along + 1))
    forward = after - before
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    frame = np.stack((forward, forward[:, ::-1] * [1, -1]), axis=1)
    directed = np.einsum("fij,fjk->fik", frame, coefficients)
    grades = _gradient_matrix(faces, directed, len(xy))[:, : len(xy)]
    crossfall = (
        np.full(len(points), BRIDGE_CROSSFALL)
        if anchors.is_empty
        else _contact_crossfall(BRIDGE_CROSSFALL, points, anchors)
    )
    limits = np.c_[road_limits[best], crossfall].ravel()

    # Junction faces carry every crossing lane's grade, including turning lanes.
    panels = shapely.STRtree(shapely.polygons(xy[faces]))
    coords = [np.asarray(axis.coords) for axis in axes]
    spans = np.concatenate([np.stack((path[:-1], path[1:]), axis=1) for path in coords])
    segments = shapely.linestrings(spans)
    segment, face = panels.query(segments, "intersects")
    hit = (
        shapely.length(shapely.intersection(segments[segment], panels.geometries[face]))
        > 1e-6
    )
    segment, face = segment[hit], face[hit]
    vector = spans[segment, 1] - spans[segment, 0]
    vector /= np.linalg.norm(vector, axis=1)[:, None]
    lane = np.einsum("fi,fij->fj", vector, coefficients[face])[:, None, :]
    travel = _gradient_matrix(faces[face], lane, len(xy))[:, : len(xy)]
    return vstack((grades, travel), format="csc"), np.r_[
        limits, np.repeat(road_limits, [len(path) - 1 for path in coords])[segment]
    ]


def _curvature_cost(xy, faces, centres, coefficients):
    bend = surface_bends(xy, faces, centres, coefficients, weight=SMOOTHING_LENGTH_M**4)
    return bend.T @ bend


def _axis_grade_change(xy, faces, index, axis, step):
    if axis.length <= 2 * step:
        return None
    coordinates = shapely.get_coordinates(axis)
    delta = np.diff(coordinates, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    valid = lengths > 0
    travelled = np.r_[0.0, np.cumsum(lengths)]
    segments = shapely.linestrings(
        np.stack((coordinates[:-1], coordinates[1:]), axis=1)[valid]
    )
    raw_segment, panel = index.query(segments, "intersects")
    cuts, owner = shapely.get_coordinates(
        shapely.intersection(segments[raw_segment], index.geometries[panel]),
        return_index=True,
    )
    segment = np.flatnonzero(valid)[raw_segment[owner]]
    local = cuts - coordinates[segment]
    station = travelled[segment] + (
        np.einsum("ij,ij->i", local, delta[segment]) / lengths[segment]
    )
    end = axis.length - step
    # The moving difference is affine between mesh and axis breaks at each offset.
    breaks = (station[:, None] + [-step, 0, step]).round(7)
    centers = np.unique(np.r_[step, end, np.clip(breaks, step, end).ravel()])
    positions = shapely.line_interpolate_point(
        axis, np.r_[centers - step, centers, centers + step]
    )
    triangle = index.nearest(positions)
    if np.any(shapely.distance(positions, index.geometries[triangle]) > 2e-6):
        return None
    height = _contact_matrix(
        xy, faces, triangle, shapely.get_coordinates(positions)
    ).tocsr()
    count = len(centers)
    rows = height[:count] - 2 * height[count : 2 * count] + height[2 * count :]
    influence = np.diff(centers, prepend=centers[0]) + np.diff(
        centers, append=centers[-1]
    )
    return rows / step**2, influence * step


def _longitudinal_profile(problem, axes):
    surface = problem.surface
    xy, faces = surface.vertices[:, :2], surface.triangles
    index = shapely.STRtree(shapely.polygons(xy[faces]))
    step = APPROACH_SLOPE_SAMPLE_M
    profiles = [
        _axis_grade_change(xy, faces, index, axis, step)
        for axis in axes
        if axis.length > 2 * step
    ]
    if not profiles or any(profile is None for profile in profiles):
        return problem
    rows, weight = zip(*profiles, strict=True)
    change = vstack(rows, format="csc")
    bend = change.multiply(np.sqrt(np.concatenate(weight))[:, None]).tocsc()
    cost = problem.objective + SMOOTHING_LENGTH_M**4 * (bend.T @ bend)
    return replace(
        problem,
        objective=triu(cost, format="csc"),
        grades_and_clearance=vstack(
            (problem.grades_and_clearance, change, -change), format="csc"
        ),
        limits=np.r_[problem.limits, np.full(2 * change.shape[0], GRADE_CHANGE_PER_M)],
    )


def _corridor_grades(panels, xy, faces, coefficients, corridors, crossfall_contacts):
    index = shapely.STRtree(panels)
    rows, bounds = [], []
    for axis, width, along, cross in corridors:
        points = np.asarray(axis.coords)
        step = np.diff(points, axis=0)
        lengths = np.linalg.norm(step, axis=1)
        valid = lengths > 1e-8
        ends = np.stack((points[:-1], points[1:]), axis=1)[valid]
        segments = shapely.linestrings(ends)
        direction = step[valid] / lengths[valid, None]
        bands = shapely.buffer(segments, width / 2, quad_segs=2)
        segment, face = index.query(bands, "intersects")
        area = shapely.area(shapely.intersection(bands[segment], panels[face]))
        segment, face = segment[area > 1e-9], face[area > 1e-9]
        forward = direction[segment]
        frame = np.stack((forward, forward[:, ::-1] * [1, -1]), axis=1)
        weights = np.einsum("fij,fjk->fik", frame, coefficients[face])
        rows.append(_gradient_matrix(faces[face], weights, len(xy))[:, : len(xy)])
        crossfall = np.full(len(face), cross)
        if crossfall_contacts:
            corners = shapely.points(xy[faces[face]])[:, :, None]
            crossfall = _contact_crossfall(cross, corners, crossfall_contacts)
            crossfall = crossfall.min(axis=1).max(axis=1)
        bounds.append(np.c_[np.full(len(face), along), crossfall].ravel())
    return vstack(rows, format="csc"), np.concatenate(bounds)


@dataclass(frozen=True, slots=True)
class _BridgeSurfaceProblem:
    surface: Mesh
    objective: csc_matrix
    linear: np.ndarray
    grades_and_clearance: csc_matrix
    limits: np.ndarray
    fixed: np.ndarray
    locked: np.ndarray

    def validate(self, heights, tie_adjustment_m):
        expected = self.surface.vertices[:, 2]
        return (
            heights.shape == expected.shape
            and np.isfinite(heights).all()
            and np.max(self.grades_and_clearance @ heights - self.limits, initial=0.0)
            <= 2e-6
            and np.all(
                abs(heights[self.fixed] - expected[self.fixed])
                <= np.where(self.locked, 0.0, tie_adjustment_m) + 2e-6
            )
        )

    def constraints(self, tie_adjustment_m):
        if not len(self.fixed):
            return (
                self.grades_and_clearance,
                self.limits,
                [clarabel.NonnegativeConeT(len(self.limits))],
            )
        heights = self.surface.vertices[self.fixed, 2]
        pins = csc_matrix(
            (np.ones(len(self.fixed)), (np.arange(len(self.fixed)), self.fixed)),
            shape=(len(self.fixed), len(self.surface.vertices)),
        )
        if not tie_adjustment_m:
            rows = vstack((self.grades_and_clearance, pins), format="csc")
            bounds = np.r_[self.limits, heights]
            return (
                rows,
                bounds,
                [
                    clarabel.NonnegativeConeT(len(self.limits)),
                    clarabel.ZeroConeT(len(self.fixed)),
                ],
            )
        scale = 1 / np.maximum(
            np.asarray(abs(self.grades_and_clearance).max(axis=1).toarray()).ravel(),
            1,
        )
        adjustable = ~self.locked
        seats = pins[adjustable]
        rows = vstack(
            (self.grades_and_clearance.multiply(scale[:, None]), seats, -seats),
            format="csc",
        )
        bounds = np.r_[
            self.limits * scale,
            heights[adjustable] + tie_adjustment_m,
            -heights[adjustable] + tie_adjustment_m,
        ]
        cones = [clarabel.NonnegativeConeT(len(bounds))]
        if self.locked.any():
            locks = pins[self.locked]
            rows = vstack((rows, locks), format="csc")
            bounds = np.r_[bounds, heights[self.locked]]
            cones.append(clarabel.ZeroConeT(locks.shape[0]))
        return rows, bounds, cones


@dataclass(frozen=True, slots=True)
class _PreparedBridgeSurface:
    problem: _BridgeSurfaceProblem
    tie_adjustment_m: float
    baseline: Mesh


def _prepare_bridge_surface(problem, tie_adjustment_m, deadline):
    baseline = problem.surface
    if not problem.validate(baseline.vertices[:, 2], tie_adjustment_m):
        baseline = _solve_bridge_surface(
            problem,
            tie_adjustment_m,
            time_limit_s=deadline - monotonic(),
            optimize=False,
        )
    if baseline is None:
        return None
    return _PreparedBridgeSurface(problem, tie_adjustment_m, baseline)


def _run_bridge_surface(job, deadline, optimize):
    if optimize:
        fitted = _solve_bridge_surface(
            job.problem, job.tie_adjustment_m, time_limit_s=deadline - monotonic()
        )
        if fitted is not None:
            return fitted
    return job.baseline


def _bridge_surface_problem(
    surface,
    axes,
    road_limits,
    anchor_edges,
    lower,
    water,
    ground,
    source,
    *,
    slab_depth=SLAB_DEPTH,
    clearance_floors=(),
    clearance_ceilings=(),
    bounded_corridors=(),
    crossfall_contacts=(),
    terrain_relief_m=0.0,
    terrain_relief_area=None,
    locked_contacts=(),
    graded_walk=None,
    allow_unanchored=False,
):
    xy, faces = surface.vertices[:, :2], surface.triangles
    anchor = shapely.union_all(anchor_edges)
    fixed = np.flatnonzero(shapely.dwithin(shapely.points(xy), anchor, 3e-6))
    if (not len(fixed) and not allow_unanchored) or any(
        shapely.dwithin(shapely.points(xy[fixed]), line, 3e-6).sum() < 2
        for line in anchor_edges
    ):
        return None
    panels, target, floor, minimum = _floor_constraints(
        surface,
        ground,
        anchor,
        lower,
        water,
        source,
        slab_depth,
        clearance_floors,
        clearance_ceilings=clearance_ceilings,
        terrain_relief_m=terrain_relief_m,
        terrain_relief_area=terrain_relief_area,
    )
    coefficients = _gradient_weights(xy, faces)
    centres = xy[faces].mean(axis=1)
    grades, limits = _grade_limits(
        xy, faces, centres, axes, road_limits, anchor, coefficients
    )
    if bounded_corridors:
        rows, bounds = _corridor_grades(
            panels, xy, faces, coefficients, bounded_corridors, crossfall_contacts
        )
        grades = vstack((grades, rows), format="csc")
        limits = np.r_[limits, bounds]
    if graded_walk is not None:
        shared = shapely.area(shapely.intersection(panels, graded_walk)) > 1e-9
        if not shared.any():
            return None
        rows = _gradient_matrix(faces[shared], coefficients[shared], len(xy))[
            :, : len(xy)
        ]
        grades = vstack((grades, rows), format="csc")
        limits = np.r_[limits, np.full(rows.shape[0], MAXIMUM_GRADE / np.sqrt(2))]
    weight = np.bincount(
        faces.ravel(), np.repeat(shapely.area(panels) / 3, 3), minlength=len(xy)
    )
    cost = diags(weight, format="csc") + _curvature_cost(
        xy, faces, centres, coefficients
    )
    return _BridgeSurfaceProblem(
        surface,
        triu(cost, format="csc"),
        -weight * target,
        vstack((grades, -grades, -floor), format="csc"),
        np.r_[limits, limits, -minimum],
        fixed,
        shapely.dwithin(
            shapely.points(xy[fixed]), shapely.union_all(locked_contacts), 3e-6
        ),
    )


def fit_bridge_surface(
    surface,
    axes,
    road_limits,
    anchor_edges,
    lower,
    water,
    ground,
    source,
    *,
    slab_depth=SLAB_DEPTH,
    clearance_floors=(),
    clearance_ceilings=(),
    terrain_relief_m=0.0,
    terrain_relief_area=None,
    bounded_corridors=(),
    crossfall_contacts=(),
    tie_adjustment_m=0.0,
    limit_grade_change=False,
    profile_axes=None,
    join_curvature=(),
    locked_contacts=(),
    optimize=None,
    deadline=None,
    graded_walk=None,
    baseline_solver=None,
):
    if optimize is None:
        optimize = getattr(source, "optimize_bridge_surfaces", True)
    problem = _bridge_surface_problem(
        surface,
        axes,
        road_limits,
        anchor_edges,
        lower,
        water,
        ground,
        source,
        slab_depth=slab_depth,
        clearance_floors=clearance_floors,
        clearance_ceilings=clearance_ceilings,
        terrain_relief_m=terrain_relief_m,
        terrain_relief_area=terrain_relief_area,
        bounded_corridors=bounded_corridors,
        crossfall_contacts=crossfall_contacts,
        locked_contacts=locked_contacts,
        graded_walk=graded_walk,
    )
    if problem is None:
        return None
    if limit_grade_change:
        problem = _longitudinal_profile(
            problem, axes if profile_axes is None else profile_axes
        )
    if deadline is None:
        deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
    if baseline_solver is not None:
        return baseline_solver(problem, deadline)
    job = _prepare_bridge_surface(problem, tie_adjustment_m, deadline)
    if job is None:
        return None
    if not optimize:
        return job.baseline
    if join_curvature:
        bounded, rows, bias = _with_join_curvature(problem, join_curvature)
        fitted = _solve_bridge_surface(
            bounded, tie_adjustment_m, time_limit_s=deadline - monotonic()
        )
        if fitted is not None:
            return fitted
        weight = SMOOTHING_LENGTH_M**4 / rows.shape[0]
        problem = replace(
            problem,
            objective=triu(problem.objective + weight * (rows.T @ rows), format="csc"),
            linear=problem.linear + weight * (rows.T @ bias),
        )
        job = replace(job, problem=problem)
    return _run_bridge_surface(job, deadline, optimize)


def _solve_bridge_surface(
    problem,
    tie_adjustment_m,
    *,
    time_limit_s=BRIDGE_SURFACE_TIME_LIMIT_S,
    optimize=True,
):
    if time_limit_s <= 0:
        return None
    surface = problem.surface
    rows, bound, cones = problem.constraints(tie_adjustment_m)
    options = clarabel.DefaultSettings()
    options.verbose = False
    options.time_limit = time_limit_s
    options.max_threads = 1
    options.tol_feas = 1e-9
    row_scale = 1 / np.maximum(abs(rows).max(axis=1).toarray().ravel(), 1)
    rows, bound, cones = pack_height_constraints(
        rows.multiply(row_scale[:, None]).tocsc(), bound * row_scale, cones
    )
    if optimize:
        scale = 1 / max(1, np.percentile(problem.objective.diagonal(), 95))
        objective, linear = problem.objective * scale, problem.linear * scale
    else:
        objective = csc_matrix(problem.objective.shape)
        linear = np.zeros_like(problem.linear)
    solution = clarabel.DefaultSolver(
        objective,
        linear,
        rows,
        bound,
        cones,
        options,
    ).solve()
    result = np.asarray(solution.x)
    if not problem.validate(result, tie_adjustment_m):
        return None
    return Mesh(np.c_[surface.vertices[:, :2], result], surface.triangles)


def _network_top(
    footprint,
    axes,
    limits,
    anchors,
    lower,
    water,
    ground,
    source,
    *,
    lattice_origin=(0.0, 0.0),
    ground_contact=None,
    ground_crossing=None,
    release_side_roads=False,
    tram_tracks=(),
    deadline=None,
    **fit,
):
    if (deadline is not None and monotonic() >= deadline) or footprint.area < 1e-7:
        return None
    try:
        breaks = ()
        if tram_tracks:
            trim = TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M
            fit["bounded_corridors"] = (
                *fit.get("bounded_corridors", ()),
                *(
                    (t.deck_axis, TRAM_BED_WIDTH_M, TRAM_GRADE_LIMIT, trim)
                    for t in tram_tracks
                ),
            )
            fit["limit_grade_change"] = True
            fit["profile_axes"] = (*axes, *(t.deck_axis for t in tram_tracks))
            breaks = tuple(
                edge for anchor in anchors for edge in ground.sections.breaks_in(anchor)
            )
        if ground_contact is not None and not ground_contact.is_empty:
            breaks = (
                *breaks,
                ground_contact.boundary,
                *ground.sections.breaks_in(ground_contact),
            )
            anchors = (*anchors, ground_contact)
        seams = () if ground_crossing is None else ground_crossing.seams
        road_ends = () if ground_crossing is None else ground_crossing.road_ends
        released = {end.seam for end in road_ends} if release_side_roads else set()
        fixed_seams = tuple(seam for seam in seams if seam not in released)
        if road_ends:
            fit["bounded_corridors"] = (
                *fit.get("bounded_corridors", ()),
                *(
                    (end.inside, end.width, end.grade, BRIDGE_CROSSFALL)
                    for end in road_ends
                ),
            )
            fit["crossfall_contacts"] = (*fit.get("crossfall_contacts", ()), *seams)
        if seams:
            breaks = (
                *breaks,
                *seams,
                *ground.sections.breaks_in(ground_crossing.footprint),
            )
            anchors = (*anchors, *fixed_seams)
        surface = patch_mesh(
            footprint, ground.height, np.asarray(lattice_origin), 4.0, breaks=breaks
        )
        top = fit_bridge_surface(
            surface,
            axes,
            limits,
            anchors,
            lower,
            water,
            ground,
            source,
            locked_contacts=fixed_seams,
            deadline=deadline,
            **fit,
        )
        if (
            top is not None
            and (
                ground_contact is None
                or ground_contact.is_empty
                or _matches_ground_contact(top, ground, ground_contact)
            )
            and (not fixed_seams or _matches_ground_seams(top, ground, fixed_seams))
        ):
            return top, close_surface(top, SLAB_DEPTH)
    except ValueError:
        return None
    return None


def _matches_ground_contact(top, ground, area, *, boundary=False):
    candidates = ground.index.query(area, "intersects")
    native = Mesh(ground.vertices, terrain_triangles(ground.quads)[candidates])
    xy, fitted, before = surface_overlay(top, native, area, boundary=boundary)
    return (
        bool(len(xy))
        and np.max(abs(face_height(top, fitted, xy) - face_height(native, before, xy)))
        <= CONTACT_TOLERANCE_M
    )


def _matches_ground_seams(top, ground, seams):
    ends = top.vertices[_sorted_boundary(top.triangles), :2]
    points = shapely.points(ends)
    edges = shapely.linestrings(ends)
    for seam in seams:
        nearby = shapely.dwithin(points, seam, CONTACT_TOLERANCE_M).all(axis=1)
        contact = shapely.union_all(edges[nearby])
        if not contact.buffer(CONTACT_TOLERANCE_M).covers(seam):
            return False
        if not _matches_ground_contact(top, ground, contact, boundary=True):
            return False
    return True


def _network_inputs(roads, outlines, approaches, buildings, *, tie_reaches=None):
    for outline in outlines:
        paths = [
            (line, tags)
            for line, tags in roads
            if id(line) in outline.carriageways
            and tags["layer"] == outline.outline_layer
        ]
        if len(paths) < 3 or len(paths) != len(outline.carriageways):
            continue
        layout = _layout(paths, outline.outline_layer, approaches)
        if layout is not None:
            yield _BridgeInput(
                outline.outline_layer,
                outline.carriageways,
                outline.footprint,
                layout,
                layout[0],
                (),
                (),
                paths,
            )
    for park in parking_deck_layouts(roads, approaches, tie_reaches=tie_reaches):
        if len(buildings.query(park.footprint, "intersects")):
            continue
        layout = BridgeLayout(
            park.footprint,
            park.axes,
            park.limits,
            park.anchors,
            park.mouths,
            park.extensions,
        )
        yield _BridgeInput(
            park.layer,
            park.sources,
            None,
            layout,
            park.elevated,
            park.cells,
            park.inferred,
            (),
        )


def ground_merge_landings(layer, anchors, mouths, extensions, approaches):
    for anchor, mouth, extension in zip(anchors, mouths, extensions, strict=True):
        key = layer, tuple(np.round(shapely.get_coordinates(mouth)[0], 6))
        approach = approaches.get(key)
        if approach is None:
            continue
        width = anchor.length
        nodes = shapely.points(approach.points)
        joins = nodes[shapely.dwithin(nodes, anchor, width)]
        if len(joins):
            # Snap-sized overlaps at the clipped apron still belong to the same road.
            landing = route_area(extension, width).buffer(CONTACT_TOLERANCE_M)
            yield from ((node, landing) for node in joins)


def _context_network_inputs(source, roads, extent, contacts):
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None or not roads:
        return
    forks = {
        (fork.structure.domain[1], tuple(np.round(stem.coords[0], 6))): (
            fork.leaves_bridge,
            branches,
        )
        for fork, ((stem, _), *branches) in mapped_bridge_fork_courses(
            graph, source.metric
        )
    }
    for layer, rows, owned, approaches in contextual_bridge_roads(
        graph, source.metric, roads, extent
    ):
        portals = (
            contacts[bridge_contact_kind(rows[0][1])]
            if approaches is None
            else approaches
        )
        layout = _layout(
            rows,
            layer,
            portals,
            allow_through=True,
            forks=forks if approaches is None else None,
        )
        if layout is not None:
            yield _BridgeInput(
                layer,
                owned,
                None,
                layout,
                layout.footprint,
                (),
                (),
                rows,
                through_approaches=approaches,
            )


def _join_busway(park, bus, pairs):
    joined = shared_carriageway_deck(park.layout, bus.layout, pairs)
    if joined is None:
        return None
    layout, bus_footprint = joined
    return bus._replace(
        carried=park.carried | bus.carried,
        layout=layout,
        elevated=park.elevated.union(bus_footprint),
        parking_cells=park.parking_cells,
        inferred_connections=park.inferred_connections,
    )


def _shared_busway_inputs(
    regular, contextual, roads, approaches, busway_contacts, buildings
):
    parking = [candidate for candidate in regular if candidate.parking_cells]
    for bus in contextual:
        if bus.paths[0][1]["class"] != "busway":
            continue
        neighbors = [
            (park, pairs)
            for park in parking
            if park.layer == bus.layer
            and park.carried.isdisjoint(bus.carried)
            and (pairs := shared_bridgeheads(park.layout, bus.layout))
        ]
        if len(neighbors) != 1:
            continue
        ((park, pairs),) = neighbors
        if joined := _join_busway(park, bus, pairs):
            yield joined

        reaches = extended_bridgehead_reaches(park.layout, bus.layout, pairs)
        alternatives = _network_inputs(
            [(line, tags) for line, tags in roads if id(line) in park.carried],
            (),
            approaches,
            buildings,
            tie_reaches=reaches,
        )
        for revised in alternatives:
            if revised.carried != park.carried:
                continue
            extended = _layout(
                bus.paths, bus.layer, busway_contacts, tie_reaches=reaches
            )
            if extended is not None and (
                joined := _join_busway(revised, bus._replace(layout=extended), pairs)
            ):
                yield joined


def _fit_network(
    layout,
    lower,
    water,
    ground,
    source,
    protected,
    *,
    contextual,
    limit_grade_change=False,
    ground_crossing=None,
    clearance_floors=(),
    rail_foundations=None,
    approach_routes=None,
    ground_replacements=(),
    tram_tracks=(),
    deadline=None,
    graded_walk=None,
    side_road_reservations=None,
):
    footprint, axes, limits, anchors, _, extensions = layout
    fits = (
        (0.0, BRIDGEHEAD_TIE_ADJUSTMENT_M) if contextual and not tram_tracks else (0.0,)
    )
    for adjustment in fits:
        fitted = _network_top(
            footprint,
            axes,
            limits,
            anchors,
            lower,
            water,
            ground,
            source,
            tie_adjustment_m=adjustment,
            limit_grade_change=limit_grade_change,
            ground_crossing=ground_crossing,
            clearance_floors=clearance_floors,
            tram_tracks=tram_tracks,
            deadline=deadline,
            graded_walk=graded_walk,
        )
        if fitted is None:
            continue
        top, solid = fitted
        if not adjustment:
            return top, solid, ()
        reserved = (
            protected
            if ground_crossing is None
            else protected.union(ground_crossing.footprint)
        )
        aprons = fit_bridgeheads(
            top, anchors, extensions, ground, reserved, float(min(limits))
        )
        if aprons is not None:
            return top, solid, aprons
    if ground_crossing is None or not ground_crossing.road_ends:
        return None
    if deadline is None:
        deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
    fit_top = partial(
        _network_top,
        footprint,
        axes,
        limits,
        anchors,
        lower,
        water,
        ground,
        source,
        limit_grade_change=limit_grade_change,
        ground_crossing=ground_crossing,
        clearance_floors=clearance_floors,
        release_side_roads=True,
        tram_tracks=tram_tracks,
        deadline=deadline,
        graded_walk=graded_walk,
    )
    fitted = fit_top()
    if fitted is None:
        return None
    reservations = side_road_reservations
    fit_aprons = partial(
        fit_side_road_aprons,
        deck=footprint,
        ends=ground_crossing.road_ends,
        ground=ground,
        protected=protected if reservations is None else reservations.obstacles,
        crossfall=BRIDGE_CROSSFALL,
        rail_foundations=rail_foundations,
        approach_routes=approach_routes,
        ground_replacements=ground_replacements,
        tram_tracks=tram_tracks,
        native_walks=None if reservations is None else reservations.native_walks,
    )
    top, solid = fitted
    trials = []
    aprons = fit_aprons(top, coupled_trials=trials)
    if aprons is not None:
        return top, solid, aprons
    for trial in trials:
        if monotonic() >= deadline:
            break
        solved_apron = []

        def solve(problem, stop, trial=trial, solved_apron=solved_apron):
            solution = fit_coupled_side_road(
                problem,
                trial,
                stop,
                optimize=getattr(source, "optimize_bridge_surfaces", True),
            )
            if solution is None:
                return None
            roof, apron = solution
            solved_apron.append(apron)
            return roof

        revised = fit_top(baseline_solver=solve)
        if revised is None:
            continue
        top, solid = revised
        aprons = fit_aprons(top, fixed_apron=(trial.contact.seam, solved_apron[0]))
        if aprons is not None:
            return top, solid, aprons
    return None


def _walkable_grade(ground, terrain, pavement):
    if not ground.extent.covers(pavement):
        return False
    nearby = ground.index.query(pavement, "intersects")
    grade = _face_gradients(
        terrain.vertices[:, :2], terrain.triangles[nearby], terrain.vertices[:, 2]
    )
    return bool(len(nearby) and np.all(np.linalg.norm(grade, axis=1) <= MAXIMUM_GRADE))


def _walk_headroom(top, terrain, pavement):
    xy, roof, floor = surface_overlay(top, terrain, pavement)
    if not len(xy):
        return -np.inf
    return (
        face_height(top, roof, xy) - face_height(terrain, floor, xy)
    ).min() - SLAB_DEPTH


def _walk_clearance(top, ground, terrain, walk):
    required = LOWER_CLEARANCE["path"] + BRIDGE_CLEARANCE_MARGIN_M
    return _walk_headroom(top, terrain, walk.pavement) >= required and _walkable_grade(
        ground, terrain, walk.approaches
    )


def _walk_access(source):
    return shapely.STRtree(
        [
            geometry
            for name, geometry, tags in source.features
            if name == "transportation"
            and tags.get("class") == "path"
            and (not ordinary_crosswalk(tags) or at_grade_width(tags) is None)
        ]
    )


def _shared_crosswalk(layout, walks, routes, protected, ground, terrain, deadline):
    ties = shapely.union_all(layout.anchors)
    candidates = sorted(
        (walk for walk in walks if walk.replaceable_source is not None),
        key=lambda walk: (walk.span.distance(ties), shapely.normalize(walk.span).wkb),
    )
    if len(candidates) < 2:
        return None
    access = _walk_access(ground.source)
    for i, receiver in enumerate(candidates):
        for omitted in candidates[i + 1 :]:
            if monotonic() >= deadline:
                return None
            plan = share_walk_crossing(
                layout.footprint, omitted, receiver, routes, protected, access
            )
            if plan is None:
                continue
            banks = shapely.union_all(
                (
                    route_area(plan.retained, receiver.width).difference(
                        layout.footprint
                    ),
                    *(route_area(path, omitted.width) for path in plan.approaches),
                )
            )
            if not banks.is_empty and (
                banks.intersects(protected)
                or not _walkable_grade(ground, terrain, banks)
            ):
                continue
            return plan, banks
    return None


def _walk_obstructions(layout, protected, routes, replacements, tracks):
    retained = ground_route_parts(carried_routes=replacements)
    roof = layout.footprint
    region = roof.buffer(MAXIMUM_DETOUR_M / 2)
    nearby = routes.query(region) if isinstance(routes, LowerRouteIndex) else routes
    if tracks:
        nearby = lower_routes_without_carried_trams(
            nearby, roof, tracks, keep_exterior=True
        )
    return shapely.union_all(
        [
            protected,
            *(
                route_area(part, width)
                for axis, tags in nearby
                if tags.get("class") != "path"
                and (width := _clearance_width(tags)) is not None
                for part in retained(axis, tags, carriageway=True)
            ),
        ]
    )


def _relocated_walk(
    layout, crossing, lower, water, ground, terrain, protected, options, deadline
):
    routes = options["approach_routes"]
    access = _walk_access(ground.source)
    roof = layout.footprint
    tracks = options["tram_tracks"]
    blocked = _walk_obstructions(
        layout, protected, routes, options["ground_replacements"], tracks
    )

    def accept(area):
        return area.is_empty or (
            protected.intersection(area).area <= 1e-7
            and _walkable_grade(ground, terrain, area)
        )

    road_ports = tuple(end.seam for end in crossing.road_ends)
    road_contacts = replace(crossing, seams=road_ports)
    for walk in sorted(
        crossing.walks, key=lambda w: w.span.distance(layout.anchors[0])
    ):
        plan = relocate_walk(layout, walk, routes, blocked, access, accept, deadline)
        if plan is None:
            continue
        pavement = route_area(plan.course, plan.width)
        reservation = (pavement.intersection(roof), LOWER_CLEARANCE["path"], pavement)
        fitted = _network_top(
            roof,
            layout.axes,
            layout.grades,
            layout.anchors,
            (*lower, reservation),
            water,
            ground,
            ground.source,
            ground_crossing=road_contacts,
            release_side_roads=True,
            limit_grade_change=options["limit_grade_change"],
            tram_tracks=tracks,
            optimize=False,
            deadline=deadline,
        )
        if fitted is not None:
            return walk, plan, reservation
    return None


def _fit_walk_crossings(
    layout, lower, water, ground, source, protected, *, deadline=None, **options
):
    crossing = options["ground_crossing"]
    if not crossing.walks or ground.patch is not None:
        return None
    if deadline is None:
        deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
    road_ports = tuple(end.seam for end in crossing.road_ends)
    footprint, axes, limits, anchors, _, _ = layout
    preview = _network_top(
        footprint,
        axes,
        limits,
        anchors,
        lower,
        water,
        ground,
        source,
        ground_crossing=replace(crossing, seams=road_ports),
        release_side_roads=True,
        limit_grade_change=options["limit_grade_change"],
        tram_tracks=options["tram_tracks"],
        optimize=False,
        deadline=deadline,
    )
    if preview is None:
        return None

    def reserve(*areas, native=False):
        if (reserved := options.get("side_road_reservations")) is not None:
            options["side_road_reservations"] = (
                reserved.with_native_walks(*areas)
                if native
                else reserved.with_obstacles(*areas)
            )

    terrain = Mesh(ground.vertices, terrain_triangles(ground.quads))
    below = tuple(
        walk
        for walk in crossing.walks
        if _walk_clearance(preview[0], ground, terrain, walk)
    )
    if below:
        crossing = crossing.separate(below)
        lower = (
            *lower,
            *(
                (walk.pavement, LOWER_CLEARANCE["path"], walk.approaches)
                for walk in below
            ),
        )
        protected = shapely.union_all((protected, *(walk.approaches for walk in below)))
        reserve(*(walk.approaches for walk in below))
        options["ground_crossing"] = crossing
        result = _fit_network(
            layout,
            lower,
            water,
            ground,
            source,
            protected,
            deadline=deadline,
            **options,
        )
        if result is not None:
            return result, crossing, lower, options["ground_replacements"], (), ()
    shared = _shared_crosswalk(
        layout,
        crossing.walks,
        options["approach_routes"],
        protected,
        ground,
        terrain,
        deadline,
    )
    if shared is not None:
        plan, banks = shared
        crossing = crossing.separate((plan.omitted,))
        replacements = (*options["ground_replacements"], plan.replacement)
        protected = protected.union(banks)
        reserve(banks, native=True)
        options.update(
            ground_crossing=crossing,
            ground_replacements=replacements,
            graded_walk=plan.receiver.pavement,
        )
        result = _fit_network(
            layout,
            lower,
            water,
            ground,
            source,
            protected,
            deadline=deadline,
            **options,
        )
        if result is not None:
            return result, crossing, lower, replacements, (), ()
    relocated = _relocated_walk(
        layout,
        crossing,
        lower,
        water,
        ground,
        terrain,
        protected,
        options,
        deadline,
    )
    relocated_walks = ()
    if relocated is not None:
        previous, plan, reservation = relocated
        crossing = crossing.separate((previous,))
        replacements = (*options["ground_replacements"], plan.replacement)
        lower = (*lower, reservation)
        protected = shapely.union_all((protected, reservation[2], plan.banks))
        reserve(reservation[2], plan.banks)
        relocated_walks = (plan,)
        options.update(ground_crossing=crossing, ground_replacements=replacements)
        result = _fit_network(
            layout,
            lower,
            water,
            ground,
            source,
            protected,
            deadline=deadline,
            **options,
        )
        if result is not None:
            return result, crossing, lower, replacements, relocated_walks, ()
    routes = options["approach_routes"]
    replacements = options["ground_replacements"]
    access = _walk_access(source)
    blocked = _walk_obstructions(
        layout, protected, routes, replacements, options["tram_tracks"]
    )
    for walk in crossing.walks:
        if monotonic() >= deadline:
            break
        if _walkable_grade(ground, terrain, walk.approaches):
            continue
        cut = fit_stepped_walk_cut(
            walk,
            footprint,
            preview[0],
            ground,
            routes,
            blocked,
            access,
            BRIDGE_CLEARANCE_MARGIN_M,
        )
        if cut is None:
            continue
        revised = crossing.separate((walk,))
        fit_options = options | {
            "ground_crossing": revised,
            "clearance_floors": cut.clearance_floors,
        }
        if (reserved := options.get("side_road_reservations")) is not None:
            fit_options["side_road_reservations"] = reserved.with_obstacles(
                cut.footprint
            )
        result = _fit_network(
            layout,
            lower,
            water,
            ground,
            source,
            protected.union(cut.footprint),
            deadline=deadline,
            **fit_options,
        )
        if result is not None:
            return result, revised, lower, replacements, relocated_walks, (cut,)
    return None


def _fit_high_side_spans(layout, lower, water, ground, source, protected, **options):
    crossing = options["ground_crossing"]
    reservations = options["side_road_reservations"]
    if (
        reservations is None
        or water
        or ground.patch is not None
        or not crossing.road_ends
    ):
        return None
    deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
    footprint, axes, limits, anchors, _, _ = layout
    preview = _network_top(
        footprint,
        axes,
        limits,
        anchors,
        lower,
        water,
        ground,
        source,
        ground_crossing=replace(
            crossing, seams=tuple(end.seam for end in crossing.road_ends)
        ),
        clearance_floors=options.get("clearance_floors", ()),
        release_side_roads=True,
        tram_tracks=options["tram_tracks"],
        limit_grade_change=options["limit_grade_change"],
        deadline=deadline,
        optimize=False,
    )
    if preview is None:
        return None
    plan = plan_side_road_spans(
        footprint,
        crossing,
        preview[0],
        ground,
        options["approach_routes"],
        reservations.obstacles,
        options["tram_tracks"],
    )
    if plan is None:
        return None
    terrain = Mesh(ground.vertices, terrain_triangles(ground.quads))
    if not all(
        _walkable_grade(ground, terrain, area) for area, _, _ in plan.lower_walks
    ):
        return None
    layout = layout._replace(
        footprint=plan.footprint,
        axes=(*(port.inside for port in plan.approaches), *layout.axes),
        grades=np.r_[[port.grade for port in plan.approaches], layout.grades],
    )
    native_walks = tuple(band for _, _, band in plan.lower_walks)
    protected = shapely.union_all((protected, *native_walks))
    lower = (*lower, *plan.lower_walks)
    replacements = (*options["ground_replacements"], *plan.replacements)
    options.update(
        ground_crossing=plan.crossing,
        ground_replacements=replacements,
        side_road_reservations=reservations.with_native_walks(*native_walks),
    )
    result = _fit_network(
        layout, lower, water, ground, source, protected, deadline=deadline, **options
    )
    if result is not None:
        return layout, (result, plan.crossing, lower, replacements, (), ())
    with_walks = _fit_walk_crossings(
        layout, lower, water, ground, source, protected, deadline=deadline, **options
    )
    return None if with_walks is None else (layout, with_walks)


def _fit_ground_approaches(plan, lower, ground, source, protected):
    layout = plan.layout
    footprint, axes, grades, anchors, _, _ = layout
    needed = footprint.buffer(TERRAIN_BLEND_M) if plan.coupled else footprint
    ground = ground.covering(needed)
    if ground is None:
        return None
    bands = tuple(anchor.buffer(1.25).intersection(footprint) for anchor in anchors)
    try:
        surface = patch_mesh(
            footprint,
            ground.height,
            np.asarray(axes[0].coords[0]),
            1.7,
            breaks=tuple(
                edge
                for band in bands
                for edge in (band.boundary, *ground.sections.breaks_in(band))
            ),
        )
        if plan.coupled:
            problem = _bridge_surface_problem(
                surface,
                axes,
                grades,
                anchors,
                lower,
                (),
                ground,
                source,
                terrain_relief_m=2 * SLAB_DEPTH,
                terrain_relief_area=plan.ground_pavement,
            )
            if problem is None:
                return None
            problem = _longitudinal_profile(problem, axes)
            fitted = fit_coupled_bridgeheads(
                [(problem, anchors, layout.extensions, float(grades.min()))],
                ground,
                protected,
            )
            if fitted is None:
                return None
            (top,), aprons = fitted
            return top, close_surface(top, SLAB_DEPTH), aprons
        top = fit_bridge_surface(
            surface,
            axes,
            grades,
            (*anchors, *bands),
            lower,
            (),
            ground,
            source,
            limit_grade_change=True,
        )
        if top is not None:
            return top, close_surface(top, SLAB_DEPTH), ()
    except (ValueError, shapely.GEOSException):
        return None
    return None


def _ground_approach_inputs(source, roads, approaches, extent):
    if extent is None:
        return
    for axis, tags in roads:
        for fork in road_bridge_ground_forks(axis, tags, approaches, extent):
            layout = fork.layout
            yield _BridgeInput(
                tags["layer"],
                frozenset({id(axis)}),
                None,
                layout,
                layout.footprint,
                (),
                (),
                (),
                fork,
            )
    for layer, owned, approach in paired_road_bridges(
        source, roads, approaches, extent
    ):
        yield _BridgeInput(
            layer,
            owned,
            None,
            approach.layout,
            approach.layout.footprint,
            (),
            (),
            (),
            approach,
        )


@dataclass(frozen=True, slots=True)
class _BridgeApproaches:
    layout: tuple
    lower: tuple
    water: tuple

    @property
    def gates(self):
        return shapely.union_all(self.layout[3])

    def height_input(self, ground, source):
        footprint, axes, grades, gates, _, extensions = self.layout
        surface = patch_mesh(footprint, ground.height, np.zeros(2), 4.0)
        problem = _bridge_surface_problem(
            surface, axes, grades, gates, self.lower, self.water, ground, source
        )
        return problem, gates, extensions, float(min(grades))


def _couple_networks(candidate, previous, decks, ground, source, protected):
    group = {len(decks): candidate}
    pending = [candidate]
    while pending:
        current = pending.pop()
        for index, other in previous.items():
            if index not in group and shapely.dwithin(
                current.gates, other.gates, 2 * TERRAIN_BLEND_M
            ):
                group[index] = other
                pending.append(other)
    if len(group) == 1:
        return None
    protected = shapely.union_all(
        [
            protected,
            *(area for item in group.values() for area, _, _ in item.lower),
            *(
                geometry
                for index, deck in enumerate(decks)
                if index not in group
                for geometry in [
                    deck.footprint,
                    *(apr.footprint for apr in deck.aprons),
                ]
            ),
        ]
    )
    try:
        inputs = [item.height_input(ground, source) for item in group.values()]
        if any(item[0] is None for item in inputs):
            return None
        profiled = [
            (_longitudinal_profile(problem, item.layout[1]), anchors, extensions, grade)
            for (problem, anchors, extensions, grade), item in zip(
                inputs, group.values(), strict=True
            )
        ]
        fitted = fit_coupled_bridgeheads(profiled, ground, protected)
        if fitted is None and any(
            trial[0] is not original[0]
            for trial, original in zip(profiled, inputs, strict=True)
        ):
            fitted = fit_coupled_bridgeheads(inputs, ground, protected)
        if fitted is None:
            return None
        tops, aprons = fitted
        solids = tuple(close_surface(top, SLAB_DEPTH) for top in tops)
    except (ValueError, shapely.GEOSException):
        return None
    for index, top, solid in zip(tuple(group)[1:], tops[1:], solids[1:], strict=True):
        decks[index] = replace(
            decks[index], top=top, solid=solid, aprons=(), piers=None, ground_seats=()
        )
    return tops[0], solids[0], aprons


def _carriageway_appearance(owned, properties, parking):
    tags = tuple(properties[key] for key in owned)
    materials = {carriageway_material(row) for row in tags}
    material = next(iter(materials)) if len(materials) == 1 else "road"
    mark_edges = (
        materials == {"road"}
        and not parking
        and all(
            row.get("class") in MARKED_ROAD_CLASSES
            and row.get("lane_markings") not in (0, "no", "0", False)
            for row in tags
        )
    )
    return material, mark_edges


def _through_tram_layouts(candidate, prepared, network, ground, lower_context):
    layout, tracks = prepared
    reaches = None
    if candidate.through_approaches is not None and tracks:
        nearby = (
            lower_context.query(layout.footprint)
            if isinstance(lower_context, LowerRouteIndex)
            else lower_context
        )
        railway = tuple(
            (axis, tags) for axis, tags in nearby if tags.get("class") == "rail"
        )
        lower = tuple(
            (area, clearance + SLAB_DEPTH + BRIDGE_CLEARANCE_MARGIN_M)
            for area, clearance, _ in _lower_routes(
                layout.footprint,
                layout.mouths,
                layout.extensions,
                railway,
                rise={"rail": BALLAST_DEPTH + RAIL_TOP_ABOVE_BED},
            )
        )
        approaches = {
            key[1]: approach for key, approach in candidate.through_approaches.items()
        }
        width = carriageway_width(candidate.paths[0][1])
        reaches = tram_bridge_ties(layout, tracks, lower, approaches, ground, width)
    if reaches is None:
        yield candidate._replace(layout=layout, elevated=layout.footprint), tracks
        return

    for approach in reaches:
        revised = _layout(
            candidate.paths,
            candidate.layer,
            candidate.through_approaches,
            allow_through=True,
            tie_reaches=approach,
        )
        if revised is None:
            continue
        prepared = road_bridge_trams(revised, candidate.layer, network)
        if prepared is not None and prepared[1]:
            revised, revised_tracks = prepared
            yield (
                candidate._replace(layout=revised, elevated=revised.footprint),
                revised_tracks,
            )


def _tram_layouts(candidates, source, ground, lower_context, claimed):
    network = None
    for contextual, candidate in candidates:
        if claimed.intersection(candidate.carried):
            continue
        layout = candidate.layout
        motor = (
            candidate.paths and bridge_contact_kind(candidate.paths[0][1]) == "motor"
        )
        if not (contextual and motor and len(layout.axes) == 1):
            yield contextual, candidate, ()
            continue
        if network is None:
            network = tram_network(getattr(source, "tram_bridge_context", ()))
        prepared = road_bridge_trams(layout, candidate.layer, network)
        if prepared is None:
            continue
        if not prepared[1]:
            yield contextual, candidate, ()
            continue
        for route, tracks in _through_tram_layouts(
            candidate, prepared, network, ground, lower_context
        ):
            yield contextual, route, tracks
            if claimed.intersection(candidate.carried):
                break


def plan_road_bridge_networks(
    source,
    vertices,
    quads,
    outlines,
    water_bodies,
    occupied,
    *,
    extent=None,
    rail_clearances=None,
    existing_decks=(),
    building_sites=None,
):
    mapped = [
        (line, tags)
        for name, line, tags in source.features
        if name == "transportation"
        and tags.get("brunnel") == "bridge"
        and tags.get("layer", 0) > 0
        and tags.get("class") in GRADE_LIMITS
        and line.geom_type in ("LineString", "MultiLineString")
    ]
    if not mapped or (
        extent is None
        and not outlines
        and not any(tags.get("service") in PARKING_SERVICE for _, tags in mapped)
    ):
        return ()
    roads = [(line, tags) for line, tags in mapped if line.geom_type == "LineString"]
    approaches, context = getattr(source, "road_bridge_context", ({}, ()))
    graph = getattr(source, "road_bridge_graph", None)
    if rail_clearances is not None and graph is not None:
        approaches = {
            **dict(mapped_relay_approaches(graph, source.metric)),
            **approaches,
        }
    all_contacts = bridge_approach_sets(source, approaches, mapped)
    contextual = (
        tuple(_context_network_inputs(source, mapped, extent, all_contacts))
        if extent is not None
        else ()
    )
    if not any(all_contacts.values()) and not contextual:
        return ()
    if building_sites is None:
        building_sites = [
            shape
            for name, shape, tags in source.features
            if name == "building"
            and tags.get("render_height", 0) > 0
            and not suppressed(tags)
        ]
    buildings = shapely.STRtree(building_sites)
    ground = BridgeGround(source, vertices, quads)
    decks, claimed, contextual_inputs = [], set(), {}
    if rail_clearances is not None:
        claimed.update(way for deck in existing_decks for way in deck.carriageways)
    transfers = GroundRoadTransfers(
        [
            *context,
            *(
                (g, tags)
                for name, g, tags in source.features
                if name == "transportation"
            ),
        ]
    )
    walkways = None
    fixed = occupied
    road_properties = {id(line): tags for line, tags in mapped}
    lower_context = getattr(source, "road_clearance_index", context)
    rail_foundations = RailFoundationIndex(source.features)
    mapped_spans = shapely.STRtree(
        [
            shape
            for name, shape, tags in source.features
            if name == "transportation"
            and tags.get("class") == "bridge"
            and shape.geom_type.endswith("Polygon")
        ]
        + [body.footprint for body in water_bodies]
    )
    regular = (
        tuple(_network_inputs(roads, outlines, approaches, buildings))
        if rail_clearances is None
        else ()
    )
    shared = _shared_busway_inputs(
        regular,
        contextual,
        roads,
        approaches,
        all_contacts.get("busway", {}),
        buildings,
    )
    candidates = chain(
        ((False, item) for item in regular if item.outline is not None),
        ((True, item) for item in shared),
        ((False, item) for item in regular if item.outline is None),
        ((True, item) for item in contextual),
        (
            (False, item)
            for item in _ground_approach_inputs(source, roads, approaches, extent)
        ),
    )
    for from_context, candidate, tram_tracks in _tram_layouts(
        candidates, source, ground, lower_context, claimed
    ):
        (
            layer,
            owned,
            outline,
            layout,
            elevated,
            bays,
            inferred,
            paths,
            ground_approaches,
            through_approaches,
        ) = candidate
        kind = bridge_contact_kind(paths[0][1]) if paths else "motor"
        footprint, axes, _, anchors, mouths, extensions = layout
        structures = shapely.union_all([fixed, *(deck.footprint for deck in decks)])
        if (
            claimed.intersection(owned)
            or footprint.intersection(structures).area > 1e-6
            or (
                through_approaches is not None
                and buildings.query(footprint, "intersects").size
            )
        ):
            continue
        clearance_floors = ()
        if rail_clearances is not None:
            if not from_context or outline is not None or bays or ground_approaches:
                continue
            clearance_floors = rail_clearances.floors(footprint)
            if not clearance_floors:
                continue
        contacts = (
            all_contacts[kind] if through_approaches is None else through_approaches
        )
        if kind == "busway" and bays:
            contacts = {**approaches, **contacts}
        landings = (
            tuple(ground_merge_landings(layer, anchors, mouths, extensions, contacts))
            if ground_approaches is None
            else ground_approaches.landings
        )
        evidence = approach_evidence(layer, mouths, contacts)
        if ground_approaches is not None:
            extensions = ground_approaches.approaches
            mouths = tuple(shapely.Point(axis.coords[0]) for axis in extensions)
        replacements = transfers.replacements(extensions, evidence)
        crossing = None
        if from_context and replacements and ground_approaches is None:
            nearby = (
                lower_context.query(footprint)
                if isinstance(lower_context, LowerRouteIndex)
                else lower_context
            )
            separated = shapely.union_all(
                (
                    structures,
                    *mapped_spans.geometries[mapped_spans.query(footprint)],
                    *(deck.footprint for deck in existing_decks),
                )
            )
            shared_ground = ground_crossings(
                footprint,
                replacements,
                nearby,
                separated,
                vehicle_mode="bus" if kind == "busway" else "motor",
                through_streets=through_approaches is not None,
            )
            if shared_ground.seams:
                crossing = shared_ground
        lower_candidates = lower_context
        if tram_tracks:
            lower_candidates = lower_routes_without_carried_trams(
                lower_context.query(elevated)
                if isinstance(lower_context, LowerRouteIndex)
                else lower_context,
                elevated,
                tram_tracks,
            )
        lower_reservations = tuple(
            lower_route_reservations(
                elevated,
                mouths,
                extensions,
                lower_candidates,
                rise={"rail": BALLAST_DEPTH + RAIL_TOP_ABOVE_BED},
                landings=landings,
                ground_joins=None if crossing is None else crossing.joins,
                carried_routes=replacements,
            )
        )
        lower = tuple(row.clearance for row in lower_reservations)
        water = [
            (body, body.footprint.intersection(footprint)) for body in water_bodies
        ]
        water = [(body, area) for body, area in water if area.area > 1e-7]
        if not lower and not water and not bays and not clearance_floors:
            continue
        lower_areas = shapely.union_all([area for area, _, _ in lower])
        fixed_terrain = (
            shapely.union_all(
                [
                    fixed,
                    *buildings.geometries,
                    *(body.footprint for body in water_bodies),
                ]
            )
            if from_context
            or (ground_approaches is not None and ground_approaches.coupled)
            else shapely.Polygon()
        )
        existing_aprons = shapely.union_all(
            [apron.footprint for deck in decks for apron in deck.aprons]
        )
        ground_pavement = None
        if ground_approaches is not None:
            ground_pavement = ground_approaches.ground_pavement
        elif crossing is not None:
            ground_pavement = crossing.footprint
        elif clearance_floors:
            ground_pavement = shapely.Polygon()
        fixed_contacts = [fixed_terrain, structures, existing_aprons]
        fixed_contacts.extend(area for _, area, _ in clearance_floors)
        protected = shapely.union_all(
            [fixed_terrain, structures, lower_areas, existing_aprons]
            + [area for _, area, _ in clearance_floors]
        )
        side_road_reservations = None
        if (
            through_approaches is not None
            and crossing is not None
            and crossing.road_ends
        ):
            native_walks = shapely.union_all(
                [row.clearance[2] for row in lower_reservations if row.ordinary_walk]
            )
            side_road_reservations = SideRoadReservations(
                shapely.union_all(
                    [
                        *fixed_contacts,
                        *(
                            row.clearance[2]
                            for row in lower_reservations
                            if not row.ordinary_walk
                        ),
                    ]
                ),
                native_walks,
            )
        result, underpass, relocated_walks, stepped_walks = None, None, (), ()
        if ground_approaches is not None:
            if (
                water
                or buildings.query(footprint, "intersects").size
                or any(
                    deck.footprint.intersection(footprint).area > 1e-6
                    for deck in outlines
                )
            ):
                continue
            if footprint.intersection(existing_aprons).area <= 1e-6:
                result = _fit_ground_approaches(
                    ground_approaches, lower, ground, source, protected
                )
        elif footprint.intersection(existing_aprons).area <= 1e-6:
            fit_options = {
                "contextual": from_context,
                "limit_grade_change": kind != "motor"
                or (from_context and (len(anchors) == 2 or len(axes) > len(paths))),
                "ground_crossing": crossing,
                "clearance_floors": clearance_floors,
                "rail_foundations": rail_foundations,
                "approach_routes": lower_context,
                "ground_replacements": replacements,
                "tram_tracks": tram_tracks,
                "side_road_reservations": side_road_reservations,
            }
            result = _fit_network(
                layout, lower, water, ground, source, protected, **fit_options
            )
            if (
                result is None
                and through_approaches is not None
                and crossing
                and not clearance_floors
            ):
                walk_fit = _fit_walk_crossings(
                    layout, lower, water, ground, source, protected, **fit_options
                )
                if walk_fit is None and crossing.road_ends:
                    deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
                    closure = close_alley_mouth(
                        crossing, footprint, lower_context, fixed_terrain, buildings
                    )
                    if closure is not None:
                        revised, removed = closure
                        retained = (*replacements, removed)
                        fit_options.update(
                            ground_crossing=revised, ground_replacements=retained
                        )
                        fitted = _fit_network(
                            layout,
                            lower,
                            water,
                            ground,
                            source,
                            protected,
                            deadline=deadline,
                            **fit_options,
                        )
                        walk_fit = (
                            (fitted, revised, lower, retained, (), ())
                            if fitted is not None
                            else _fit_walk_crossings(
                                layout,
                                lower,
                                water,
                                ground,
                                source,
                                protected,
                                deadline=deadline,
                                **fit_options,
                            )
                        )
                if walk_fit is None:
                    span_fit = _fit_high_side_spans(
                        layout, lower, water, ground, source, protected, **fit_options
                    )
                    if span_fit is not None:
                        layout, walk_fit = span_fit
                        footprint, axes = layout.footprint, layout.axes
                if walk_fit is not None:
                    (
                        result,
                        crossing,
                        lower,
                        replacements,
                        relocated_walks,
                        stepped_walks,
                    ) = walk_fit
                    lower_areas = shapely.union_all(
                        [
                            *(area for area, _, _ in lower),
                            *(
                                walk.footprint.intersection(footprint)
                                for walk in stepped_walks
                            ),
                        ]
                    )
                    ground_pavement = crossing.footprint
        if (
            result is None
            and kind == "service"
            and not water
            and crossing is None
            and not clearance_floors
        ):
            from .service_underpasses import fit_service_underpass

            underpass = fit_service_underpass(
                layout,
                lower,
                context,
                ground,
                source,
                shapely.union_all((fixed_terrain, structures, existing_aprons)),
            )
            if underpass is not None:
                lower_areas = underpass.pavement.footprint
                result = (
                    underpass.deck,
                    close_surface(underpass.deck, SLAB_DEPTH),
                    (underpass.pavement,),
                )
        if (
            from_context
            and underpass is None
            and crossing is None
            and not clearance_floors
        ):
            data = _BridgeApproaches(layout, lower, tuple(water))
            if result is None:
                result = _couple_networks(
                    data, contextual_inputs, decks, ground, source, fixed_terrain
                )
            if result is not None:
                contextual_inputs[len(decks)] = data
        if result is None:
            continue
        top, solid, aprons = result
        if clearance_floors and not fits_under_road_decks(
            top, footprint, layer, (*existing_decks, *decks)
        ):
            continue
        rail_reservations = rail_foundations.query(footprint)
        pier_reservations = [area for _, _, area in lower]
        pier_reservations.extend(walk.footprint for walk in stepped_walks)
        if crossing is not None:
            pier_reservations.append(ground_pavement)
        if underpass is not None:
            pier_reservations.append(underpass.pavement.footprint)
        material, mark_edges = _carriageway_appearance(owned, road_properties, bays)
        seats = ()
        if ground_approaches is not None:
            if walkways is None:
                walkways = shapely.STRtree(
                    [
                        route_area(geometry, width)
                        for name, geometry, tags in source.features
                        if name == "transportation"
                        and tags.get("subclass") in {"footway", "pedestrian"}
                        and tags.get("foot") not in NON_PUBLIC
                        and tags.get("access") not in NON_PUBLIC
                        and (width := at_grade_width(tags)) is not None
                    ]
                )
            if len(walkways):
                seats = bridge_seats_at_anchors(
                    top,
                    ground_approaches.ground_pavement,
                    anchors,
                    vertices,
                    terrain_triangles(quads),
                    walkways,
                    protected,
                )
        dividers = (
            network_lane_paint(
                [
                    (axis, tags, carriageway_width(tags))
                    for axis, (_, tags) in zip(axes[-len(paths) :], paths, strict=True)
                ],
                footprint,
                edge_lines=kind == "busway" and bool(bays),
            )
            if paths
            else None
        )
        decks.append(
            RoadBridgeNetwork(
                footprint,
                lower_areas,
                shapely.union_all([*pier_reservations, *rail_reservations]),
                layer,
                owned,
                outline,
                top,
                solid,
                anchors,
                axes,
                bays,
                inferred,
                aprons,
                road_material=material,
                edge_markings=mark_edges,
                lane_dividers=dividers,
                retaining_edges=underpass.retaining_edges
                if underpass is not None
                else None,
                ground_pavement=ground_pavement,
                ground_replacements=replacements,
                ground_seats=seats,
                ground_seams=() if crossing is None else crossing.seams,
                tram_tracks=tram_tracks,
                relocated_walks=relocated_walks,
                stepped_walks=stepped_walks,
            )
        )
        claimed.update(owned)
    return tuple(decks)


def _approach_contacts(apron, routes, carried):
    retained = ground_route_parts(carried_routes=carried)
    contacts = (
        apron.intersection(route_area(part, width))
        for axis, tags in routes
        if (width := at_grade_width(tags)) is not None
        and axis.dwithin(apron, width / 2)
        for part in retained(axis, tags, carriageway=tags.get("class") in GRADE_LIMITS)
    )
    return shapely.union_all(
        [
            polygon
            for contact in contacts
            for polygon in shapely.get_parts(contact)
            if polygon.area > 1e-8
        ]
    )


def _fit_isolated_road_bridge(
    axis, tags, approaches, local, occupied, context, transfers, *, alignment=None
):
    source = local.source
    layer, grade = tags["layer"], GRADE_LIMITS[tags["class"]]
    keys = tuple(map(tuple, np.round(np.asarray(axis.coords)[[0, -1]], 6)))
    contacts = source.road_bridge_context[0]
    width = carriageway_width(tags)
    course = axis if alignment is None else alignment.axis
    span = route_area(course, width)
    reach = DESIGN_TIE_IN_M + grade / GRADE_CHANGE_PER_M
    tested_paths = set()
    # Adjacent tie sections can straddle different terrain breaks.
    shifts = (0.0, -APPROACH_SLOPE_SAMPLE_M, APPROACH_SLOPE_SAMPLE_M)
    for shift in shifts if alignment is None else shifts[:1]:
        extended = extend_carriageway(
            course, width, approaches, tie_reaches=dict.fromkeys(keys, reach + shift)
        )
        if extended is None:
            continue
        path, anchors, mouths, extensions = extended
        if (key := path.wkb) in tested_paths:
            continue
        tested_paths.add(key)
        footprint = route_area(path, width)
        if (
            footprint.geom_type != "Polygon"
            or footprint.intersection(occupied).area > 1e-6
        ):
            continue
        ground = local.covering(footprint)
        if ground is None:
            continue
        replacements = transfers.replacements(
            extensions, approach_evidence(layer, mouths, contacts)
        )
        lower = tuple(
            _lower_routes(
                span, mouths, extensions, context, carried_routes=replacements
            )
        )
        if not lower:
            continue
        apron = footprint.difference(span)
        ground_contact = (
            None
            if alignment is None
            else _approach_contacts(apron, context, replacements)
        )
        result = _network_top(
            footprint,
            (path,),
            np.array([grade]),
            anchors,
            lower,
            (),
            ground,
            source,
            lattice_origin=axis.coords[0],
            ground_contact=ground_contact,
            limit_grade_change=True,
        )
        if result is None:
            continue
        top, solid = result
        exclusion = shapely.union_all([reservation for _, _, reservation in lower])
        owned = frozenset({id(axis)})
        material, edge_markings = _carriageway_appearance(owned, {id(axis): tags}, ())
        road_widths = (
            ()
            if alignment is None
            else ((shapely.normalize(alignment.lower_axis), alignment.lower_width),)
        )
        return RoadBridgeNetwork(
            footprint,
            exclusion,
            exclusion,
            layer,
            owned,
            None,
            top,
            solid,
            anchors,
            (path,),
            road_material=material,
            edge_markings=edge_markings,
            lane_dividers=network_lane_paint([(path, tags, width)], footprint),
            ground_pavement=apron,
            ground_replacements=replacements,
            road_widths=road_widths,
        )
    return None


def _remaining_lane_alignment(axis, tags, context, ground_axes):
    span = route_area(axis, carriageway_width(tags))
    nearby = context.query(span) if isinstance(context, LowerRouteIndex) else context
    return separate_bridge_lane(
        axis,
        tags,
        (
            (lower, props)
            for lower, props in nearby
            if shapely.normalize(lower) in ground_axes
        ),
    )


def _lane_clearance_context(context, alignment):
    chosen = shapely.normalize(alignment.lower_axis)
    return tuple(
        (
            lower,
            tags
            | {
                "width": alignment.lower_width
                if shapely.normalize(lower) == chosen
                else width
            },
        )
        if tags.get("class") in GRADE_LIMITS
        and (width := at_grade_width(tags)) is not None
        else (lower, tags)
        for lower, tags in context
    )


def fit_remaining_road_crossings(source, vertices, quads, extent, occupied, claimed):
    transport = tuple(
        (axis, tags) for name, axis, tags in source.features if name == "transportation"
    )
    gaps = unresolved_road_crossings(transport, (), extent)
    roads = [
        (axis, tags)
        for axis, tags in transport
        if id(axis) in gaps
        and id(axis) not in claimed
        and axis.geom_type == "LineString"
        and bridge_contact_kind(tags) == "motor"
    ]
    if not roads:
        return ()
    contacts, context = getattr(source, "road_bridge_context", ({}, ()))
    lower_context = getattr(source, "road_clearance_index", context)
    transfers = GroundRoadTransfers([*context, *transport])
    local = BridgeGround(source, vertices, quads)
    ground_axes = {
        shapely.normalize(part)
        for route, tags in transport
        if tags.get("class") in GRADE_LIMITS and at_grade_width(tags) is not None
        for part in shapely.get_parts(route)
        if part.geom_type == "LineString"
    }
    decks = []
    for axis, tags in roads:
        layer = tags["layer"]
        keys = tuple(map(tuple, np.round(np.asarray(axis.coords)[[0, -1]], 6)))
        approaches = [contacts.get((layer, key)) for key in keys]
        directions = route_directions(tags)
        if (
            any(a is None for a in approaches)
            or (1 in directions and not (approaches[0].entry and approaches[1].exit))
            or (-1 in directions and not (approaches[1].entry and approaches[0].exit))
        ):
            continue
        deck = _fit_isolated_road_bridge(
            axis, tags, approaches, local, occupied, lower_context, transfers
        )
        alignment = (
            _remaining_lane_alignment(axis, tags, lower_context, ground_axes)
            if deck is None
            else None
        )
        if alignment is not None:
            deck = _fit_isolated_road_bridge(
                axis,
                tags,
                approaches,
                local,
                occupied,
                _lane_clearance_context(context, alignment),
                transfers,
                alignment=alignment,
            )
        if deck is not None:
            decks.append(deck)
            occupied = occupied.union(deck.footprint)
            ground_axes.difference_update(axis for axis, _ in deck.road_widths)
    return tuple(decks)


def _bridge_edge_paint(footprint, anchors):
    inset = footprint.buffer(-EDGE_PAINT_INSET_M, join_style="round")
    barrier_openings = shapely.union_all(anchors).buffer(2 * EDGE_PAINT_INSET_M)
    sides = inset.boundary.difference(barrier_openings)
    return sides.buffer(EDGE_PAINT_WIDTH_M / 2, cap_style="flat", quad_segs=2)


def _with_join_curvature(problem, tracks):
    matrix = vstack([track[0] for track in tracks], format="csc")
    bias = np.concatenate([track[1] for track in tracks])
    bounded = replace(
        problem,
        grades_and_clearance=vstack(
            (problem.grades_and_clearance, matrix, -matrix), format="csc"
        ),
        limits=np.r_[
            problem.limits, GRADE_CHANGE_PER_M - bias, GRADE_CHANGE_PER_M + bias
        ],
    )
    return bounded, matrix, bias


def _fit_parent_join(link, deck, problem, top):
    tracks = tuple(parent_join_curvature(link, deck, top))
    if not tracks:
        return top, problem
    bounded, matrix, bias = _with_join_curvature(problem, tracks)
    vertices = top.vertices
    if np.max(abs(matrix @ vertices[:, 2] + bias)) <= GRADE_CHANGE_PER_M + 1e-7:
        return top, bounded
    free = shapely.dwithin(
        shapely.points(vertices[:, :2]), link.deck_edge, PORTAL_GRADING_REACH_M
    )
    free[problem.fixed] = False
    free = np.flatnonzero(free)
    heights = fit_height_adjustment(
        vertices[:, 2],
        bounded.grades_and_clearance,
        bounded.limits,
        problem.objective,
        free,
        np.zeros(len(free)),
        GRADE_BUDGET,
    )
    if heights is None:
        return top, problem
    return Mesh(np.c_[vertices[:, :2], heights], top.triangles), bounded


def _fit_bridge_deck_link(
    link, deck, context, ground, source, lower_tunnels, approach_floors
):
    mouth = shapely.Point(link.axis.coords[-1])
    lower = tuple(_lower_routes(link.footprint, (mouth,), (link.ground_axis,), context))
    tunnels = tuple(
        (
            Mesh(tunnel.bore.points.reshape(-1, 3), tunnel.bore.faces),
            tunnel.bore.footprint,
            tunnel.bore.clearance + 0.15,
        )
        for tunnel in lower_tunnels
        if tunnel.bore.footprint.intersection(link.footprint).area > 1e-7
    )
    clearance_floors = (
        *tunnels,
        *(
            floor
            for floor in approach_floors
            if floor[1].intersection(link.footprint).area > 1e-7
        ),
    )
    shoulder = link.deck_edge.buffer(2.0).boundary.intersection(link.footprint)
    if shoulder.length < link.width / 2:
        return None

    def target(xy):
        points = shapely.points(xy)
        start = shapely.distance(points, link.deck_edge)
        stop = shapely.distance(points, link.ground_edge)
        blend = np.maximum(start - 2.0, 0.0) / np.maximum(start + stop - 2.0, 1.0)
        return (1 - blend) * deck.height(xy) + blend * ground.height(xy)

    surface = patch_mesh(link.footprint, target, np.zeros(2), 3.0, breaks=(shoulder,))
    anchors = link.deck_edge, link.ground_edge
    problem = _bridge_surface_problem(
        surface,
        (link.axis,),
        np.array([GRADE_LIMITS[link.tags["class"]]]),
        (*anchors, shoulder),
        lower,
        (),
        ground,
        source,
        clearance_floors=clearance_floors,
    )
    deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
    job = (
        _prepare_bridge_surface(problem, 0.0, deadline) if problem is not None else None
    )
    if job is None:
        return None
    optimize = getattr(source, "optimize_bridge_surfaces", True)
    top = _run_bridge_surface(job, deadline, optimize)
    if optimize:
        try:
            top, problem = _fit_parent_join(link, deck, problem, top)
        except (ValueError, shapely.GEOSException):
            pass
    lower_routes = shapely.union_all([area for area, _, _ in lower])
    exclusions = shapely.union_all(
        [*(area for _, _, area in lower), *(area for _, area, _ in clearance_floors)]
    )
    paint, ground_paint = bridge_link_paint(link)
    candidate = RoadBridgeNetwork(
        link.footprint,
        lower_routes,
        exclusions,
        link.tags["layer"],
        frozenset({link.key}),
        None,
        top,
        close_surface(top, SLAB_DEPTH),
        (link.ground_edge,),
        (link.axis,),
        lane_dividers=paint,
        ground_paint=ground_paint,
        deck_seams=(link.deck_edge,),
    )
    return candidate, problem


def _deck_link_requests(source, decks, extent):
    parents = [deck for deck in decks if deck.stack_spacing and deck.prescribed_profile]
    if not parents:
        return (), ()
    roads = [
        (axis, tags)
        for name, axis, tags in source.features
        if name == "transportation"
        and tags.get("brunnel") == "bridge"
        and tags.get("class") in GRADE_LIMITS
        and axis.geom_type == "LineString"
    ]
    _, context = getattr(source, "road_bridge_context", ({}, ()))
    requests = tuple(
        (deck, link)
        for deck in parents
        for link in bridge_deck_links(deck, roads, context)
        if extent.intersects(link.footprint)
    )
    return requests, context


def _fit_deck_link_requests(
    source, requests, context, ground_for, occupied, lower_tunnels, approach_floors
):
    result, revisions, problems = [], {}, []
    for deck, link in requests:
        if link.footprint.intersection(occupied).area > 1e-6:
            continue
        ground = ground_for(link.footprint)
        if ground is None:
            continue
        try:
            fitted = _fit_bridge_deck_link(
                link, deck, context, ground, source, lower_tunnels, approach_floors
            )
        except (ValueError, shapely.GEOSException):
            continue
        if fitted is None:
            continue
        candidate, problem = fitted
        result.append(candidate)
        problems.append((link, candidate.top, problem))
        occupied = occupied.union(link.footprint)
        revisions[id(deck)] = revisions.get(id(deck), shapely.Polygon()).union(
            link.deck_fill
        )
    return tuple(result), revisions, problems


def _finish_landing_patch(ground, fitted, grade, networks, profiles, context):
    patch = fitted.patch
    surface = patch.mesh
    try:
        adjusted = fit_landing_profiles(
            surface, grade, profiles, PORTAL_GRADING_REACH_M
        )
    except (ValueError, shapely.GEOSException):
        adjusted = None
    if adjusted is not None:
        surface, *decks = adjusted
        networks = tuple(
            replace(
                item,
                top=top,
                solid=close_surface(top, SLAB_DEPTH),
                piers=None,
                ground_seats=(),
            )
            for item, top in zip(networks, decks, strict=True)
        )
    try:
        protected = [item.footprint for item in networks]
        for axis, tags in context:
            width = at_grade_width(tags)
            if width is not None and axis.dwithin(patch.footprint, width):
                protected.append(route_area(axis, width))
        surface = smooth_landing_shoulders(surface, ground.height, grade, protected)
    except (ValueError, shapely.GEOSException):
        pass
    if surface is patch.mesh:
        return networks, fitted
    return networks, BridgeGround(
        fitted.source, ground.vertices, ground.quads, replace(patch, mesh=surface)
    )


def fit_road_deck_landings(
    source,
    decks,
    ground_for,
    extent,
    occupied,
    protected,
    lower_tunnels,
    *,
    approach_floors=(),
):
    requests, context = _deck_link_requests(source, decks, extent)
    if not requests:
        return (), {}, None
    occupied = shapely.union_all(occupied)
    options = occupied, lower_tunnels, approach_floors
    links = tuple(link for _, link in requests)
    for ground, patch, grade in landing_grade_candidates(
        links, context, ground_for, protected
    ):
        fitted = BridgeGround(source, ground.vertices, ground.quads, patch)
        networks, revisions, profiles = _fit_deck_link_requests(
            source, requests, context, lambda _, ground=fitted: ground, *options
        )
        if len(networks) == len(requests):
            networks, fitted = _finish_landing_patch(
                ground, fitted, grade, networks, profiles, context
            )
            return networks, revisions, fitted
    pavement = defaultdict(list)
    receivers = set()
    for _, link in requests:
        receivers.add(shapely.normalize(link.ground_axis))
        pavement[GRADE_LIMITS[link.tags["class"]]].append(
            route_area(link.ground_axis, link.ground_width)
        )
    landing = shapely.union_all([area for roads in pavement.values() for area in roads])
    reach = 4 * max(link.width for _, link in requests)
    region = shapely.union_all(
        [landing.buffer(reach), *(link.footprint for _, link in requests)]
    )
    ground = ground_for(region)
    if ground is not None:
        preserved = list(protected)
        for axis, tags in context:
            width = at_grade_width(tags)
            if (
                width is None
                or not axis.dwithin(landing, reach)
                or shapely.normalize(axis) in receivers
            ):
                continue
            preserved.append(route_area(axis, width))
        fit = fit_road_grades(
            ground.vertices,
            ground.quads,
            pavement,
            tuple(preserved),
        )
        if fit.vertices is not ground.vertices:
            fitted = BridgeGround(source, fit.vertices, ground.quads)
            networks, revisions, _ = _fit_deck_link_requests(
                source, requests, context, lambda _: fitted, *options
            )
            if len(networks) == len(requests):
                return networks, revisions, fitted
    networks, revisions, _ = _fit_deck_link_requests(
        source, requests, context, ground_for, *options
    )
    return networks, revisions, None


def _draw_pavement_paint(meshes, deck, extent):
    markings = list(parking_bay_lines(deck.parking_cells))
    if deck.edge_markings:
        markings.extend(
            shapely.get_parts(
                _bridge_edge_paint(deck.footprint, deck.pavement_contacts)
            )
        )
    if deck.lane_dividers is not None:
        markings.extend(shapely.get_parts(deck.lane_dividers))
    markings = [
        part.intersection(extent) for part in markings if part.intersects(extent)
    ]
    draw_projected_paint(meshes, markings, deck.top.vertices, deck.top.triangles)


def _draw_wet_pier(meshes, pier, surface, panels, bed):
    faces = panels.query(pier, "intersects")
    xy, owners = shapely.get_coordinates(
        shapely.intersection(pier, panels.geometries[faces]), return_index=True
    )
    heights = face_height(surface, faces[owners], xy)
    if len(heights):
        seat = float(heights.max()) - SLAB_DEPTH
        if seat <= heights.min():
            return draw_pier(meshes, pier, lambda xy: np.full(len(xy), seat), bed)
    return False


def _pier_candidates(deck, extent, seats):
    if deck.relocated_columns:
        seats = shapely.union_all(
            [seats, *(pier.footprint for pier in deck.relocated_columns)]
        )
    for axis in deck.axes:
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                axis, np.arange(18.0, axis.length - 12.0, 24.0)
            )
        )
        for point in points:
            pier = shapely.Point(point).buffer(0.8, quad_segs=3)
            if (
                extent.intersects(pier)
                and not deck.pier_exclusions.intersects(pier)
                and not seats.intersects(pier)
                and deck.footprint.covers(pier)
            ):
                yield point, pier


def _dry_pier_height(deck, point, pier, height, regional_height, extent):
    upper = deck.height(point[None, :])[0] - SLAB_DEPTH
    sample = height if extent.covers(pier) else regional_height
    ground = float(sample(point[None, :])[0])
    if upper - ground > 0.25:
        return ground - 1.0, upper
    return None


def network_dry_supports(deck, height, regional_height, extent, water):
    seats = shapely.union_all([seat.footprint for seat in deck.ground_seats])
    for point, pier in _pier_candidates(deck, extent, seats):
        if not water.intersects(pier) and (
            bounds := _dry_pier_height(
                deck, point, pier, height, regional_height, extent
            )
        ):
            yield pier, *bounds


def draw_road_bridge_network(
    meshes, deck, height, regional_height, extent, *, water, footing_height
):
    target = meshes
    bounds = extent.bounds

    def add(material, vertices, faces):
        local, triangles = crop_triangles(vertices, np.asarray(faces), bounds)
        if len(triangles):
            target.add(material, local, triangles)

    meshes = SimpleNamespace(add=add)
    top_count = len(deck.top.triangles)
    solid, size = slab_for_rendering(deck.solid, top_count)
    if deck.tram_tracks:
        draw_road_bridge_trams(meshes, deck)
    else:
        meshes.add(deck.road_material, solid.vertices, solid.triangles[:size])
    meshes.add("bridge deck", solid.vertices, solid.triangles[size:])
    _draw_pavement_paint(meshes, deck, extent)
    if deck.retaining_edges is not None:
        vertical_faces(meshes, "retaining wall", *deck.retaining_edges)
    edges = _sorted_boundary(deck.solid.triangles[:top_count])
    ab = deck.solid.vertices[edges]
    xy = ab[:, :, :2]
    openings = shapely.union_all((*deck.pavement_contacts, *deck.ground_seams)).buffer(
        0.25
    )
    segments = shapely.linestrings(xy)
    useful = shapely.dwithin(segments, extent, ROAD_DECK_GUARD_WIDTH_M)
    seats = shapely.union_all([seat.footprint for seat in deck.ground_seats])
    guard_cuts = openings.union(seats.buffer(CONTACT_TOLERANCE_M))
    guards = shapely.difference(segments[useful], guard_cuts)
    guards, owner = shapely.get_parts(guards, return_index=True)
    for line, ends in zip(guards, ab[useful][owner], strict=True):
        if line.length < 0.05:
            continue
        a, b = ends
        vector = b[:2] - a[:2]
        length = np.linalg.norm(vector)
        run = vector / length
        side = run[::-1] * [1, -1] * ROAD_DECK_GUARD_WIDTH_M
        first, last = np.asarray(line.coords)[[0, -1]]
        footprint = shapely.Polygon([first, last, last + side, first + side])
        grade = (b[2] - a[2]) / length
        slab(
            meshes,
            "bridge deck",
            footprint,
            lambda points, a=a, run=run, grade=grade: (
                a[2] + ((points - a[:2]) @ run) * grade + 0.92
            ),
            0.92,
        )
    draw_road_bridge_bents(meshes, deck.bents)
    draw_road_bridge_piers(meshes, deck.relocated_piers)
    for truss in deck.through_trusses:
        meshes.add(
            default_surface("bridge.steel_truss", "truss"),
            truss.mesh.vertices,
            truss.mesh.triangles,
        )
    supports = [
        pier.footprint
        for pier in deck.relocated_columns
        if extent.intersects(pier.footprint)
    ]
    if deck.piers is not None:
        draw_road_bridge_piers(meshes, deck.piers)
        supports.extend(
            pier.footprint for pier in deck.piers if extent.intersects(pier.footprint)
        )
        return tuple(supports)
    wet_panels = None
    for point, pier in _pier_candidates(deck, extent, seats):
        if water.intersects(pier):
            if wet_panels is None:
                xy = deck.top.vertices[deck.top.triangles, :2]
                wet_panels = shapely.STRtree(shapely.polygons(xy))
            if _draw_wet_pier(meshes, pier, deck.top, wet_panels, footing_height):
                supports.append(pier)
        elif pier_heights := _dry_pier_height(
            deck, point, pier, height, regional_height, extent
        ):
            lower, upper = pier_heights
            slab(
                meshes,
                "bridge deck",
                pier,
                lambda xy, z=upper: np.full(len(xy), z),
                upper - lower,
            )
            supports.append(pier)
    return tuple(supports)
