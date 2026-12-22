"""Construct road bridges from connected elevated centerlines."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from itertools import product
from time import monotonic
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, diags, eye, hstack, vstack

from outshine.architecture.construction import default_surface
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import face_polygons
from outshine.geometry.route_sections import profile_triangles, route_sections
from outshine.geometry.surface_overlay import face_height, triangle_weights
from outshine.terrain.ground_surface import (
    ROAD_AXIS_SNAP_M,
    ROAD_WIDTH,
    GroundRouteReplacement,
    at_grade_width,
    ground_route_parts,
    indexed_surface_elevations,
    replace_terrain_patch,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import terrain_height

from .bridge_approaches import bridge_approach_sets, bridge_contact_kind, road_tie_in
from .bridge_ground_crossings import ordinary_crosswalk
from .bridge_passages import GRADE_CHANGE_PER_M
from .bridges import slab
from .deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from .ground_road_transfers import GroundRoadTransfers
from .horizontal import plan_horizontal_axis
from .passage_pavement import GroundSections, pavement_ground_cells, sample_profile
from .profile_floor import pack_profile_floor
from .rail_parameters import TRAM_BED_WIDTH_M
from .road_grade_contacts import APPROACH_SLOPE_SAMPLE_M
from .road_grades import GRADE_LIMITS, carriageway_width
from .surface import close_surface
from .viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct, carried_clearance

ROAD_BRIDGE_TYPE = "bridge.concrete_slab"
PIER_INTERVAL_M = 24.0
DECK_END_SNAP_M = 2e-6
DECK_END_STEP_M = 0.15
ROAD_PROFILE_TIME_LIMIT_S = 2.0
PROFILE_CONTACT_TOLERANCE = 2e-6
LINPROG_INFEASIBLE = 2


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
    underlying_decks: shapely.Geometry | None = None
    ground_replacements: tuple[GroundRouteReplacement, ...] = ()

    @property
    def lower_reservation(self):
        if self.underlying_decks is None:
            return self.footprint
        return self.footprint.difference(self.underlying_decks)

    @cached_property
    def _elevations(self):
        return indexed_surface_elevations((self.top.vertices, self.top.triangles))

    def height(self, xy):
        xy = np.asarray(xy)
        return self._elevations(xy.reshape(-1, 2)).reshape(xy.shape[:-1])


@dataclass(frozen=True)
class RoadCrossingGap:
    layer: int
    axis: shapely.LineString
    crossings: shapely.Geometry
    shared_with_light_rail: bool = False


@dataclass(frozen=True, slots=True)
class RoadDeckEndGap:
    layer: int
    fragment: shapely.LineString
    height_step_m: float
    source_way: int | None = None


def unjoined_road_deck_ends(
    axis, remaining, deck, extent, ground_height, *, source_way=None
):
    for fragment in shapely.get_parts(remaining.difference(deck.footprint)):
        if fragment.geom_type != "LineString" or fragment.is_empty:
            continue
        ends = shapely.points(np.asarray(fragment.coords)[[0, -1]])
        on_deck = shapely.dwithin(ends, deck.pavement, DECK_END_SNAP_M)
        terminal = shapely.dwithin(ends, axis.boundary, DECK_END_SNAP_M)
        if on_deck.sum() != 1 or not terminal[~on_deck].all():
            continue
        contact = ends[on_deck][0]
        if not extent.covers(contact):
            continue
        xy = shapely.get_coordinates(contact)
        step = float(abs(deck.height(xy)[0] - ground_height(xy)[0]))
        if step > DECK_END_STEP_M:
            yield RoadDeckEndGap(deck.outline_layer, fragment, step, source_way)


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
    def __init__(self, source, vertices, quads, patch=None):
        self.source = source
        self.vertices = vertices
        self.extent = shapely.box(*vertices[0, :2], *vertices[-1, :2])
        self.quads = quads
        self.patch = patch
        self._patch_height = None
        if patch is not None:
            surface = patch.mesh
            self._patch_height = indexed_surface_elevations(
                (surface.vertices, surface.triangles)
            )

    @cached_property
    def index(self):
        ground, faces = self.vertices, terrain_triangles(self.quads)
        if self.patch is not None:
            surface = self.patch.mesh
            ground, faces = replace_terrain_patch(
                ground, faces, surface.vertices, surface.triangles
            )
        return shapely.STRtree(face_polygons(ground[faces, :2]))

    @cached_property
    def sections(self):
        patches = () if self.patch is None else (self.patch,)
        return GroundSections(self.vertices, self.quads, self._base_height, patches)

    def covering(self, area, margin=APPROACH_SLOPE_SAMPLE_M):
        if self.extent.covers(area):
            return self
        terrain = getattr(self.source, "road_terrain", None)
        if terrain is None:
            return None
        bounds = np.asarray(area.bounds) + margin * np.array([-1, -1, 1, 1])
        grid = terrain.grid_for_bounds(bounds)
        if grid is None:
            return None
        ground = BridgeGround(self.source, *grid, patch=self.patch)
        return ground if ground.extent.covers(area) else None

    def _base_height(self, points):
        local = shapely.intersects_xy(self.extent, points[:, 0], points[:, 1])
        heights = np.empty(len(points))
        if local.any():
            heights[local] = terrain_height(self.vertices, points[local])
        if not local.all():
            heights[~local] = self.source.height(points[~local])
        return heights

    def height(self, points):
        if self._patch_height is None:
            return self._base_height(points)
        heights = self._patch_height(points)
        outside = ~np.isfinite(heights)
        if outside.any():
            heights[outside] = self._base_height(points[outside])
        return heights

    def _area_heights(self, area):
        indices = self.index.query(area, "intersects")
        overlay = shapely.intersection(self.index.geometries[indices], area)
        outside = area.difference(self.extent)
        points = shapely.get_coordinates(
            np.r_[overlay, shapely.segmentize(outside, 1.75)]
        )
        return self.height(points)

    def maximum(self, area):
        return float(self._area_heights(area).max(initial=-np.inf))

    def minimum(self, area):
        return float(self._area_heights(area).min(initial=np.inf))

    def elevation_range(self, area):
        heights = self._area_heights(area)
        return float(heights.min(initial=np.inf)), float(heights.max(initial=-np.inf))

    def section_clearance_floor(self, cells, lower):
        index = shapely.STRtree(cells)
        floors = np.full(len(cells) + 1, -np.inf)
        for area, clearance, _ in lower:
            for panel in index.query(area, "intersects"):
                required = (
                    self.maximum(area.intersection(cells[panel]))
                    + clearance
                    + SLAB_DEPTH
                    + 0.15
                )
                rows = slice(panel, panel + 2)
                floors[rows] = np.maximum(floors[rows], required)
        return floors

    def deck_floor(self, pavement, station, lower=()):
        # Both surfaces are affine over each overlap polygon.
        face, _, cells = pavement_ground_cells(pavement, self.index)
        points, owner = shapely.get_coordinates(cells, return_index=True)
        fitted_faces = face[owner]
        clearance = np.zeros(len(points))
        if lower:
            areas, gaps, _ = zip(*lower, strict=True)
            area, cell = shapely.STRtree(cells).query(areas, "intersects")
            overlap = shapely.intersection(np.asarray(areas)[area], cells[cell])
            valid = shapely.area(overlap) > 0
            xy, hit = shapely.get_coordinates(overlap[valid], return_index=True)
            points = np.vstack((points, xy))
            fitted_faces = np.r_[fitted_faces, face[cell[valid][hit]]]
            clearance = np.r_[
                clearance, np.asarray(gaps)[area[valid][hit]] + SLAB_DEPTH + 0.15
            ]
        road = pavement.triangles[fitted_faces]
        weights = triangle_weights(pavement.points[road], points)
        sections = pavement.sections[road]
        along = (station[sections] * weights).sum(axis=1)
        margin = np.maximum(
            clearance, 0.035 * np.clip(np.minimum(along, station[-1] - along) / 5, 0, 1)
        )
        offsets = (pavement.offsets[road] * weights).sum(axis=1)
        floor = self.height(points) + margin - offsets
        owners = np.broadcast_to(np.arange(len(road))[:, None], sections.shape)
        rows = csr_matrix(
            (weights.ravel(), (owners.ravel(), sections.ravel())),
            shape=(len(road), len(station)),
        )
        return rows, floor


def _clearance_width(tags):
    kind = tags.get("class")
    if kind in ROAD_WIDTH:
        return carriageway_width(tags)
    if kind in {"rail", "transit"}:
        return 2 * TRAM_BED_WIDTH_M
    return None


class LowerRouteIndex:
    def __init__(self, features):
        routes = [
            (axis, tags, width / 2)
            for axis, tags in features
            if (width := _clearance_width(tags)) is not None and not axis.is_empty
        ]
        self.routes = tuple((axis, tags) for axis, tags, _ in routes)
        parts, self.owners = shapely.get_parts(
            [axis for axis, _ in self.routes], return_index=True
        )
        padding = np.array([radius for _, _, radius in routes])[self.owners]
        bounds = shapely.bounds(parts)
        bounds += padding[:, None] * [-1, -1, 1, 1]
        bounds[:, :2] = np.nextafter(bounds[:, :2], -np.inf)
        bounds[:, 2:] = np.nextafter(bounds[:, 2:], np.inf)
        self.index = shapely.STRtree(shapely.box(*bounds.T))

    def query(self, footprint):
        matches = np.unique(self.owners[self.index.query(footprint)])
        return (self.routes[i] for i in matches)


@dataclass(frozen=True, slots=True)
class LowerRouteReservation:
    clearance: tuple[shapely.Geometry, float, shapely.Geometry]
    ordinary_walk: bool


def lower_route_reservations(
    footprint,
    mouths,
    approaches,
    features,
    *,
    rise=None,
    landings=(),
    ground_joins=None,
    carried_routes=(),
):
    approaches = tuple(zip(mouths, approaches, strict=True))
    toes = tuple(shapely.get_point(approach, -1) for _, approach in approaches)
    retained = ground_route_parts(carried_routes=carried_routes)
    if isinstance(features, LowerRouteIndex):
        features = features.query(footprint)
    selected = (
        (piece, axis, tags)
        for axis, tags in features
        for piece in (
            retained(axis, tags, carriageway=True)
            if carried_routes and tags.get("class") in GRADE_LIMITS
            else (axis,)
        )
    )
    for axis, original, tags in selected:
        kind = tags.get("class")
        width = _clearance_width(tags)
        if width is None or not shapely.dwithin(footprint, axis, width / 2):
            continue
        overlap = route_area(axis, width).intersection(footprint)
        if axis is not original and not overlap.is_empty:
            overlap = overlap.difference(footprint.boundary.buffer(ROAD_AXIS_SNAP_M))
            # Traffic at a tie is on the same carriageway and shares its pavement.
            for toe in toes:
                if axis.dwithin(toe, ROAD_AXIS_SNAP_M):
                    overlap = overlap.difference(toe.buffer(width))
        if ground_joins is not None and original in ground_joins:
            overlap = overlap.difference(ground_joins[original])
        if kind in ROAD_WIDTH and (not carried_routes or kind not in GRADE_LIMITS):
            for mouth, approach in approaches:
                if axis.distance(mouth) < 1e-6:
                    overlap = overlap.difference(approach.buffer(width))
                elif kind in GRADE_LIMITS and axis.dwithin(approach, 2e-6):
                    shared = shapely.line_merge(
                        axis.intersection(approach.buffer(2e-6, cap_style="flat"))
                    )
                    for section in shapely.get_parts(shared):
                        if section.length >= width / 2:
                            overlap = overlap.difference(
                                section.buffer(width / 2 + 2e-6, quad_segs=2)
                            )
        for junction, landing in landings:
            if not overlap.intersects(landing):
                continue
            if kind == "path" or (
                kind in ROAD_WIDTH
                and np.any(
                    shapely.dwithin(
                        shapely.points(shapely.get_coordinates(axis)), junction, 2e-6
                    )
                )
            ):
                overlap = overlap.difference(landing)
        if overlap.area > 1e-8:
            support_width = max(width, ROAD_WIDTH.get(kind, width))
            yield LowerRouteReservation(
                (
                    overlap,
                    LOWER_CLEARANCE.get(kind, DEFAULT_ROAD_CLEARANCE_M)
                    + (rise.get(kind, 0.0) if rise else 0.0),
                    route_area(axis, support_width),
                ),
                ordinary_crosswalk(tags),
            )


def _lower_routes(*args, **kwargs):
    return (route.clearance for route in lower_route_reservations(*args, **kwargs))


def _maximum_mesh_heights(surface, cells):
    projected = face_polygons(surface.vertices[surface.triangles, :2])
    panel, face = shapely.STRtree(projected).query(cells, "intersects")
    areas = shapely.intersection(cells[panel], projected[face])
    positive = shapely.area(areas) > 0
    xy, hit = shapely.get_coordinates(areas[positive], return_index=True)
    high = np.full(len(cells), -np.inf)
    np.maximum.at(
        high, panel[positive][hit], face_height(surface, face[positive][hit], xy)
    )
    return high


def _deck_panel_bounds(deck, cells, index):
    if not isinstance(deck, Viaduct):
        heights = _maximum_mesh_heights(deck.top, cells)
        clearance = carried_clearance(getattr(deck, "tram_tracks", ()))
        for panel in np.flatnonzero(np.isfinite(heights)):
            yield panel, heights[panel], clearance
        return
    for panel in index.query(deck.footprint, "intersects"):
        overlap = cells[panel].intersection(deck.footprint)
        if overlap.area > 1e-7:
            clearance = (
                carried_clearance(deck.tracks)
                if deck.tracks or overlap.intersects(deck.pavement)
                else LOWER_CLEARANCE["path"]
            )
            yield panel, deck.height(shapely.get_coordinates(overlap)).max(), clearance


def _deck_floor_bounds(cells, offsets, beneath):
    floors = np.full(len(cells) + 1, -np.inf)
    covered = np.zeros(len(cells), dtype=bool)
    if not beneath:
        return floors, covered
    index = shapely.STRtree(cells)
    for deck in beneath:
        for panel, highest, clearance in _deck_panel_bounds(deck, cells, index):
            covered[panel] = True
            rows = slice(panel, panel + 2)
            required = highest + clearance + SLAB_DEPTH + 0.15
            floors[rows] = np.maximum(floors[rows], required - offsets[rows])
    return floors, covered


def _pier_candidates(station, sections, footprint, exclusions):
    limit = station[-1] - PIER_INTERVAL_M / 2
    for mark in np.arange(PIER_INTERVAL_M, limit, PIER_INTERVAL_M):
        index = int(np.searchsorted(station, mark))
        xy = sections[index].mean(axis=0)
        post = shapely.Point(xy).buffer(0.65, quad_segs=2)
        if footprint.covers(post) and not exclusions.intersects(post):
            yield station[index], xy, post


def _supported_over_decks(station, sections, footprint, exclusions, covered):
    piers = _pier_candidates(station, sections, footprint, exclusions)
    supports = np.r_[0.0, [s for s, _, _ in piers], station[-1]]
    span = 2 * PIER_INTERVAL_M + np.diff(station).max()
    panels = np.searchsorted(station, supports)
    return all(
        run <= span or not covered[start:end].any()
        for start, end, run in zip(
            panels[:-1], panels[1:], np.diff(supports), strict=True
        )
    )


def _solve(guide, pavement, minimum, ground_floor, grade, end_grade, *, optimize):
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
    floor, surface = ground_floor
    portal_slope = slope[[0, -1]]
    portal_bend = GRADE_CHANGE_PER_M * (distance[[0, -1]] + APPROACH_SLOPE_SAMPLE_M)
    base = vstack(
        (gradient, -gradient, curvature, -curvature, portal_slope, -portal_slope)
    )
    bound = np.r_[
        grade - bias,
        grade + bias,
        smooth,
        smooth,
        end_grade + portal_bend,
        -end_grade + portal_bend,
    ]
    limits = [(height if np.isfinite(height) else None, None) for height in minimum]
    limits[0] = (prior[0], prior[0])
    limits[-1] = (prior[-1], prior[-1])

    def valid(z):
        return (
            z.shape == prior.shape
            and np.isfinite(z).all()
            and np.max(abs(z[[0, -1]] - prior[[0, -1]])) <= PROFILE_CONTACT_TOLERANCE
            and np.max(minimum - z) <= PROFILE_CONTACT_TOLERANCE
            and np.max(base @ z - bound) <= PROFILE_CONTACT_TOLERANCE
            and np.max(surface - floor @ z, initial=0.0) <= PROFILE_CONTACT_TOLERANCE
        )

    deadline = monotonic() + ROAD_PROFILE_TIME_LIMIT_S
    baseline = prior if valid(prior) else None
    if baseline is not None and not optimize:
        return baseline
    packed_floor, packed_surface = pack_profile_floor(floor, surface)
    constraints = vstack((base, -packed_floor), format="csc")
    maximum = np.r_[bound, -packed_surface]

    def fit(cost, matrix, upper, bounds):
        remaining = deadline - monotonic()
        if remaining <= 0:
            return None
        return linprog(
            cost,
            A_ub=matrix,
            b_ub=upper,
            bounds=bounds,
            method="highs",
            options={"time_limit": remaining},
        )

    def verified(result):
        if result is None or result.x is None:
            return None
        elevations = np.asarray(result.x)[:count]
        return elevations if valid(elevations) else None

    if baseline is None:
        attempt = fit(np.zeros(count), constraints, maximum, limits)
        baseline = verified(attempt)
        if (
            baseline is None
            and attempt is not None
            and attempt.status != LINPROG_INFEASIBLE
            and len(packed_surface) < len(surface)
        ):
            baseline = verified(
                fit(
                    np.zeros(count),
                    vstack((base, -floor), format="csc"),
                    np.r_[bound, -surface],
                    limits,
                )
            )
    if baseline is None or not optimize:
        return baseline

    unit = eye(count, format="csr")
    bends = eye(count - 2, format="csr")
    matrix = vstack(
        (
            hstack((unit, -unit, csr_matrix((count, count - 2)))),
            hstack((-unit, -unit, csr_matrix((count, count - 2)))),
            hstack((constraints, csr_matrix((constraints.shape[0], 2 * count - 2)))),
            hstack((curvature, csr_matrix((count - 2, count)), -bends)),
            hstack((-curvature, csr_matrix((count - 2, count)), -bends)),
        ),
        format="csc",
    )
    smoothed = verified(
        fit(
            np.r_[np.zeros(count), np.full(count, 1 / count), np.full(count - 2, 24.0)],
            matrix,
            np.r_[prior, -prior, maximum, np.zeros(2 * (count - 2))],
            limits + [(0, None)] * (2 * count - 2),
        )
    )
    return baseline if smoothed is None else smoothed


def _fit(
    line,
    tags,
    approaches,
    features,
    occupied,
    ground,
    claimed,
    transfers,
    decks=(),
    *,
    extended_approaches=False,
):
    width = carriageway_width(tags)
    mouths = np.asarray(line.coords)[[0, -1]]
    paths = tuple(
        shapely.LineString([mouth, *approach.points[1:]])
        for mouth, approach in zip(mouths, approaches, strict=True)
    )
    ends = tuple(_bridge_seats(path, width, extended_approaches) for path in paths)
    if not all(ends):
        return None
    pairs = product(*ends)
    nominal = next(pairs)
    evidence = tuple(source for approach in approaches for source in approach.sources)
    for pair in pairs if extended_approaches else (nominal,):
        bridge = _fit_course(
            line,
            tags,
            paths,
            pair,
            evidence,
            features,
            occupied,
            ground,
            claimed,
            transfers,
            decks,
        )
        if bridge is not None:
            return bridge
    return None


def _bridge_seats(path, width, extended_approaches):
    tip, lead = np.asarray(path.coords)[:2]
    difference = lead - tip
    length = np.linalg.norm(difference)
    if length == 0:
        return ()
    reach = min(18.0, length / 2)
    nominal = shapely.LineString([tip, tip + reach / length * difference])
    if not extended_approaches:
        return (nominal,)
    remote = road_tie_in(path, width, path.length)
    if remote is not None and remote.length > nominal.length + ROAD_AXIS_SNAP_M:
        return (nominal, remote)
    return (nominal,)


def _fit_course(
    line,
    tags,
    paths,
    extensions,
    evidence,
    features,
    occupied,
    ground,
    claimed,
    transfers,
    decks,
):
    width = carriageway_width(tags)
    mouths = np.asarray(line.coords)[[0, -1]]
    extended = shapely.LineString(
        np.vstack((extensions[0].coords[:0:-1], line.coords, extensions[1].coords[1:]))
    )
    prepared = _sections(extended, width)
    if prepared is None:
        return None
    station, sections, cells, footprint = prepared
    if footprint.intersection(occupied).area > 1e-7:
        return None
    reaches = np.array([axis.length for axis in extensions])
    tangent = np.minimum(
        APPROACH_SLOPE_SAMPLE_M, [path.length for path in paths] - reaches
    )
    anchors = np.array([axis.coords[-1] for axis in extensions])
    beside = shapely.get_coordinates(
        shapely.line_interpolate_point(paths, reaches + tangent)
    )
    sample_min = np.minimum(footprint.bounds[:2], beside.min(axis=0))
    sample_max = np.maximum(footprint.bounds[2:], beside.max(axis=0))
    ground = ground.covering(shapely.box(*sample_min, *sample_max), margin=0.0)
    if ground is None:
        return None
    replacements = transfers.replacements(extensions, evidence)
    lower = tuple(
        _lower_routes(
            footprint,
            shapely.points(mouths),
            extensions,
            features,
            carried_routes=replacements,
        )
    )
    overlapping = [
        deck for deck in decks if deck.footprint.intersection(footprint).area > 1e-7
    ]
    if any(deck.outline_layer >= tags["layer"] for deck in overlapping):
        return None
    if not lower and not overlapping:
        return None
    guide = SimpleNamespace(station=station, sections=sections, stair_contacts=())
    try:
        pavement = sample_profile(guide, ground.sections)
        low, _ = pavement.offset_bounds()
        minimum, covered = _deck_floor_bounds(cells, low, overlapping)
        floor = ground.deck_floor(pavement, station, lower)
        end_grade = (ground.height(beside) - ground.height(anchors)) / tangent * [-1, 1]
    except ValueError:
        return None
    height = _solve(
        guide,
        pavement,
        minimum,
        floor,
        GRADE_LIMITS[tags["class"]],
        end_grade,
        optimize=getattr(ground.source, "optimize_bridge_surfaces", True),
    )
    if height is None:
        return None
    exclusion = shapely.union_all([area for _, _, area in lower])
    underlying = None
    if overlapping:
        underlying = shapely.union_all([deck.footprint for deck in overlapping])
        exclusion = exclusion.union(underlying)
        if not _supported_over_decks(station, sections, footprint, exclusion, covered):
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
        exclusion,
        tags["layer"],
        claimed,
        top,
        width,
        station,
        sections,
        slice(start, finish + 1),
        underlying,
        replacements,
    )


def plan_road_bridges(
    source, vertices, quads, occupied, claimed, *, decks=(), extended_approaches=False
):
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
    motor, context = getattr(source, "road_bridge_context", ({}, ()))
    contacts = bridge_approach_sets(source, motor, candidates)
    if not any(contacts.values()):
        return ()
    ground = None
    bridges = []
    lower_context = getattr(source, "road_clearance_index", context)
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
    for line, tags in sorted(candidates, key=lambda entry: entry[1]["layer"]):
        keys = tuple(map(tuple, np.round(np.asarray(line.coords)[[0, -1]], 6)))
        portals = contacts[bridge_contact_kind(tags)]
        approaches = tuple(portals.get((tags["layer"], key)) for key in keys)
        if all(approach is not None for approach in approaches):
            if ground is None:
                ground = BridgeGround(source, vertices, quads)
            bridge = _fit(
                line,
                tags,
                approaches,
                lower_context,
                occupied,
                ground,
                frozenset({id(line)}),
                transfers,
                (*decks, *bridges),
                extended_approaches=extended_approaches,
            )
            if bridge is not None:
                bridges.append(bridge)
    return tuple(bridges)


def unresolved_road_crossings(transport, carried, extent, *, shared_decks=None):
    upper, lower = [], []
    light_rail = defaultdict(list)
    for geometry, tags in transport:
        kind = tags.get("class")
        if not geometry.geom_type.endswith("LineString"):
            continue
        layer = tags.get("layer", 1)
        if tags.get("brunnel") == "bridge" and layer > 0:
            if kind in GRADE_LIMITS:
                upper.append((geometry, layer, bridge_contact_kind(tags)))
            elif kind == "transit" and tags.get("subclass") == "light_rail":
                light_rail[layer].extend(shapely.get_parts(geometry))
        elif kind in GRADE_LIMITS and at_grade_width(tags) is not None:
            lower.extend(shapely.get_parts(geometry))
    if not upper or not lower:
        return {}
    index = shapely.STRtree(lower)
    light_rail = {layer: shapely.STRtree(axes) for layer, axes in light_rail.items()}
    areas = {}
    unresolved = {}
    for geometry, layer, contact in upper:
        if layer not in areas:
            areas[layer] = shapely.union_all(
                [area for level, area in carried if level == layer]
            )
        for line in shapely.get_parts(geometry):
            local = line.intersection(extent)
            crossings = index.geometries[index.query(local, "crosses")]
            if not len(crossings):
                continue
            contacts = shapely.intersection(line.boundary, shapely.boundary(crossings))
            joints = shapely.union_all(
                shapely.difference(shapely.intersection(local, crossings), contacts)
            )
            missing = joints.difference(areas[layer])
            if shared_decks and (deck := shared_decks.get(id(geometry))) is not None:
                missing = missing.difference(deck)
            if not missing.is_empty:
                shared = False
                if contact == "service" and (rail := light_rail.get(layer)) is not None:
                    candidates = rail.query(local, "dwithin", distance=DECK_END_SNAP_M)
                    coverage = shapely.union_all(
                        shapely.buffer(rail.geometries[candidates], DECK_END_SNAP_M)
                    )
                    shared = coverage.covers(local)
                unresolved.setdefault(id(geometry), []).append(
                    RoadCrossingGap(layer, line, missing, shared)
                )
    return unresolved


def road_bridge_supports(bridge, height, extent):
    for _, xy, post in _pier_candidates(
        bridge.station, bridge.sections, bridge.footprint, bridge.pier_exclusions
    ):
        if not extent.covers(post):
            continue
        upper = bridge.height(xy[None, :])[0] - SLAB_DEPTH
        ground = float(height(xy[None, :])[0])
        if upper - ground > 0.05:
            yield post, ground - 0.05, upper


def draw_road_bridge(meshes, bridge, height, extent):
    body = close_surface(bridge.top, SLAB_DEPTH)
    count = len(bridge.top.triangles)
    meshes.add(
        default_surface(ROAD_BRIDGE_TYPE, "wearing_course"),
        body.vertices,
        body.triangles[:count],
    )
    meshes.add(
        default_surface(ROAD_BRIDGE_TYPE, "deck"), body.vertices, body.triangles[count:]
    )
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
        meshes.add(
            default_surface(ROAD_BRIDGE_TYPE, "parapet"), rail.vertices, rail.triangles
        )
    for post, lower, upper in road_bridge_supports(bridge, height, extent):
        slab(
            meshes,
            default_surface(ROAD_BRIDGE_TYPE, "pier"),
            post,
            lambda xy, top=upper: np.full(len(xy), top),
            upper - lower,
        )
