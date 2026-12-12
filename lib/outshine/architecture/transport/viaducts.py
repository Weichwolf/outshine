"""Associate bridge outlines with carried roads and fit clearance above lower routes."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from shapely.ops import substring

from outshine.architecture.transport.bridge_junctions import bridge_routes
from outshine.architecture.transport.bridge_lane_layout import network_lane_paint
from outshine.architecture.transport.bridge_truss import (
    draw_box_sides,
    draw_double_deck_truss,
    draw_through_truss,
    draw_tower_truss,
    longitudinal_edges,
    truss_floor_recesses,
)
from outshine.architecture.transport.bridges import (
    DECK_EDGE_ALIGNMENT,
    GUARD_INSET_M,
    GUARD_POST_HALF_WIDTH_M,
    draw_pier,
    edge_girders,
    edge_guards,
    fit_joined_road_span,
    mapped_bridge_outlines,
    retaining_edge_guards,
    slab,
)
from outshine.architecture.transport.bus_deck_joints import join_bus_decks
from outshine.architecture.transport.cable_stayed_bridges import (
    CableStayedDesign,
    concrete_start_approach,
)
from outshine.architecture.transport.deck_grades import (
    DeckGrade,
    RoadDeckCorrection,
    RoadDeckLift,
    TerminalDeckGrade,
    fit_deck_grade,
    fit_road_deck_lift,
)
from outshine.architecture.transport.pavement_paint import draw_projected_paint
from outshine.architecture.transport.platform_surfaces import draw_elevated_platform
from outshine.architecture.transport.rail_deck_curves import deck_curve
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.shared_deck_roads import shared_deck_carriageways
from outshine.architecture.transport.suspension_bridges import (
    ConcreteApproach,
    suspension_deck_plane,
)
from outshine.architecture.transport.viaduct_road_contacts import (
    carried_road_ends,
    connected_road_pieces,
    is_road_landing,
)
from outshine.architecture.transport.viaduct_tracks import (
    ViaductTrack,
    _track_parts,
    draw_viaduct_tracks,
    light_rail_deck_tracks,
    viaduct_tracks,
)
from outshine.architecture.transport.water_span import (
    WATERWAY_HEADROOM_M,
    solve_water_span,
)
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.terrain.ground_surface import (
    ROAD_AXIS_SNAP_M,
    ROAD_WIDTH,
    clip_route_areas,
    mapped_carriageway_width,
    mapped_lane_count,
    partition_triangles,
    path_material,
    path_width,
    route_area,
)

SLAB_DEPTH = 1.0
DEFAULT_ROAD_CLEARANCE_M = 4.8
PIER_DECK_CONTACT_M = 0.03
PIER_TERRAIN_EMBED_M = 0.20
LOWER_CLEARANCE = {"path": 2.7, "track": 2.7, "rail": 5.4, "transit": 5.4}
PIER_RADIUS_M = 0.95
COVER_PIER_SPAN_M = 36.0
COVER_PROFILE_ALLOWANCE_M = 0.60
MAX_WALKABLE_COVER_GRADE = 0.02
VEHICLE_CLEARANCE_M = 4.8


def carried_clearance(tracks):
    if not tracks:
        return VEHICLE_CLEARANCE_M
    return max(
        VEHICLE_CLEARANCE_M,
        LOWER_CLEARANCE["rail"] + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
    )


def _stack_clearance(tracks):
    return carried_clearance(tracks) + SLAB_DEPTH + 0.15


@dataclass(frozen=True)
class Viaduct:
    footprint: shapely.Geometry
    pavement: shapely.Geometry
    outline_layer: int
    carriageways: frozenset
    lower_routes: shapely.Geometry
    origin: np.ndarray
    direction: np.ndarray
    length: float
    elevation: float
    grade: float
    walks: tuple[tuple[int, shapely.Geometry], ...] = ()
    supports: tuple[tuple[np.ndarray, shapely.Polygon], ...] | None = None
    cross_grade: float = 0.0
    tracks: tuple[ViaductTrack, ...] = ()
    lane_space: shapely.Geometry = field(default_factory=shapely.Polygon)
    stack_spacing: float | None = None
    shore_approaches: tuple = ()
    outline_id: int | None = None
    concrete_approach: shapely.Geometry = field(default_factory=shapely.Polygon)
    prescribed_profile: bool = False
    steel_truss: bool = False
    road_paint: shapely.Geometry | None = None
    stayed_spans: tuple[tuple[CableStayedDesign, shapely.Geometry], ...] = ()
    stayed_approach: shapely.Geometry = field(default_factory=shapely.Polygon)
    deck_grade: (
        DeckGrade | RoadDeckLift | RoadDeckCorrection | TerminalDeckGrade | None
    ) = None
    walk_materials: tuple[tuple[int, str], ...] = ()
    water_crossing: shapely.Geometry = field(default_factory=shapely.Polygon)
    shared_road_sources: frozenset[int] = frozenset()
    stack_footprint: shapely.Geometry | None = None
    road_layer: int | None = None
    guard_contacts: tuple[shapely.Geometry, ...] = ()
    carriageway_uses: frozenset[tuple[str, int]] = frozenset()
    uncut_footprint: shapely.Geometry | None = None

    @property
    def carriageway_layer(self):
        return self.outline_layer if self.road_layer is None else self.road_layer

    @property
    def stack_key(self):
        if self.stack_spacing is None:
            return None
        outline = (
            self.footprint if self.stack_footprint is None else self.stack_footprint
        )
        return self.outline_id, self.outline_layer - bool(self.stack_spacing), outline

    @cached_property
    def gradient(self):
        transversal = self.direction[::-1] * [-1, 1]
        return self.direction * self.grade + transversal * self.cross_grade

    def surface_gradient(self, point):
        if self.deck_grade is None:
            return self.gradient
        return self.gradient + self.deck_grade.gradient_at(point)

    def _surface_height(self, points, underside):
        xy = np.asarray(points)
        height = self.elevation + (xy - self.origin) @ self.gradient
        if self.deck_grade is not None:
            height += self.deck_grade.height(xy)
        if underside:
            height -= SLAB_DEPTH
        for approach in self.shore_approaches:
            if approach.crosses_deck:
                continue
            samples = approach.heights(xy.reshape(-1, 2)).reshape(height.shape)
            if underside:
                samples -= approach.slab_depth
            height = np.where(np.isfinite(samples), samples, height)
        return height

    def height(self, points):
        return self._surface_height(points, False)

    def soffit(self, points):
        return self._surface_height(points, True)

    @property
    def lower_reservation(self):
        if self.supports is None:
            return self.footprint
        return shapely.union_all([column for _, column in self.supports])


def footprint_axis(footprint):
    points = shapely.get_coordinates(footprint.minimum_rotated_rectangle)
    sides = np.diff(points, axis=0)
    lengths = np.linalg.norm(sides, axis=1)
    along = sides[lengths.argmax()] / lengths.max()
    if along[np.argmax(abs(along))] < 0:
        along = -along
    positions = shapely.get_coordinates(footprint) @ along
    return along, positions.min(), positions.max()


def _aligned_routes(footprint, along, candidates):
    for geom, tags in candidates:
        kind = tags["class"]
        width = (
            path_width(tags)
            if kind == "path"
            else mapped_carriageway_width(tags) or ROAD_WIDTH.get(kind)
        )
        if not width:
            continue
        for line in shapely.get_parts(geom.intersection(footprint)):
            if line.geom_type != "LineString" or not line.length:
                continue
            start, end = shapely.get_coordinates(line)[[0, -1]]
            if abs((end - start) @ along) >= 0.9 * line.length:
                yield line, id(geom), tags, width


def carried_routes(footprint, along, candidates):
    for row in _aligned_routes(footprint, along, candidates):
        line, _, _, width = row
        if line.length >= 2 * width:
            yield row


def _deck_path_material(tags):
    return path_material(tags) if tags.get("surface") else "paving"


def _carried_walks(footprint, direction, routes, layer, occupied):
    paths = (
        (geom, tags)
        for geom, tags in routes
        if tags["class"] == "path" and tags.get("layer", 1) == layer
    )
    walks, materials = [], {}
    for axis, key, tags, width in carried_routes(footprint, direction, paths):
        area = route_area(axis, width).intersection(footprint).difference(occupied)
        if area.area > 1e-6:
            walks.append((key, area))
            materials[key] = _deck_path_material(tags)
    return tuple(walks), tuple(materials.items())


def clearance_surfaces(footprint, lower, mouths=None):
    for geom, tags in lower:
        kind = tags["class"]
        width = mapped_carriageway_width(tags) or ROAD_WIDTH.get(kind, 4.0)
        overlap = clip_route_areas((route_area(geom, width),), footprint)
        if overlap.area == 0:
            continue
        if mouths and is_road_landing(geom, tags, footprint, width, mouths):
            yield overlap, None, None
        else:
            points = shapely.get_coordinates(shapely.segmentize(overlap, 2.0))
            yield overlap, points, LOWER_CLEARANCE.get(kind, DEFAULT_ROAD_CLEARANCE_M)


def _deck_extension_clears(deck, extension, lower, water, height):
    if extension.is_empty or extension.area <= 1e-9:
        return True
    wet = polygonal_area(extension.intersection(water))
    dry = polygonal_area(extension.difference(wet))
    checks = [
        (shapely.get_coordinates(shapely.segmentize(area, 0.5)), clearance)
        for area, clearance in ((dry, 0.0), (wet, WATERWAY_HEADROOM_M))
        if not area.is_empty
    ]
    checks.extend(
        (xy, clearance) for _, xy, clearance in clearance_surfaces(extension, lower)
    )
    return all(
        np.all(deck.soffit(xy) >= height(xy) + clearance) for xy, clearance in checks
    )


def _closed_service_aliases(track, upper, footprint):
    by_layer = defaultdict(list)
    for line, layer in track.source_parts:
        by_layer[layer].append(line.buffer(2e-6))
    traces = {layer: shapely.union_all(parts) for layer, parts in by_layer.items()}
    aliases = set()
    for axis, tags in upper:
        if (
            tags["class"] != "service"
            or tags.get("motor_vehicle", tags.get("access")) != "no"
            or (trace := traces.get(tags.get("layer", 1))) is None
            or not trace.intersects(axis)
        ):
            continue
        local = axis.intersection(footprint)
        if local.length > 0 and trace.covers(local):
            aliases.add(id(axis))
    return aliases


def _seat_light_rail(deck, upper, carried):
    walks = shapely.union_all([area for _, area in deck.walks])
    retained = carried
    for track in light_rail_deck_tracks(
        deck.footprint, deck.outline_layer, deck.direction, upper
    ):
        aliases = _closed_service_aliases(track, upper, deck.footprint)
        roads = [row for row in retained if row[1] not in aliases]
        lanes = shapely.union_all(
            [route_area(axis, carriageway_width(tags)) for axis, _, tags, _ in roads]
        ).intersection(deck.footprint)
        occupied = lanes.union(walks)
        curved = deck_curve(
            track.axis, track.recipe, (other.axis for other in deck.tracks)
        )
        if curved is not track.axis and tuple(
            _track_parts(
                replace(track, axis=curved), deck, deck.footprint.envelope, occupied
            )
        ):
            track = replace(track, axis=curved)
        elif not tuple(_track_parts(track, deck, deck.footprint.envelope, occupied)):
            continue
        retained = roads
        deck = replace(
            deck,
            tracks=(*deck.tracks, track),
            carriageways=deck.carriageways | aliases,
            lane_space=lanes,
            road_paint=_viaduct_road_paint(roads, upper, deck.pavement, lanes),
        )
    return deck


def _viaduct_carriageways(footprint, layer, along, length, upper, tracks):
    by_layer = defaultdict(list)
    road_axes = _aligned_routes(
        footprint,
        along,
        ((geom, tags) for geom, tags in upper if tags["class"] != "path"),
    )
    for route in connected_road_pieces(road_axes):
        by_layer[route[2].get("layer", 1)].append(route)
    carried = by_layer.get(layer, ())
    if not carried and len(by_layer) == 1:
        (carried,) = by_layer.values()
    shared = ()
    if layer in by_layer and by_layer.get(layer + 1):
        walks = _carried_walks(footprint, along, upper, layer, shapely.Polygon())[0]
        reserved = shapely.union_all(
            [
                *(area for _, area in walks),
                *(route_area(track.axis, BALLAST_WIDTH) for track in tracks),
            ]
        )
        shared = shared_deck_carriageways(
            footprint, along, length, carried, by_layer[layer + 1], reserved
        )
    return (*carried, *shared), shared


def _contained_carriageways(footprint, layer, upper, carried, occupied):
    owned = {key for _, key, _, _ in carried}
    rim = footprint.boundary
    interior = footprint.buffer(ROAD_AXIS_SNAP_M)
    candidates = sorted(upper, key=lambda row: (row[1].get("id") or 0, row[0].wkb))
    for axis, tags in candidates:
        if (
            id(axis) in owned
            or tags.get("class") not in GRADE_LIMITS
            or tags.get("brunnel") != "bridge"
            or tags.get("layer", 1) != layer
            or axis.geom_type != "LineString"
            or axis.is_empty
            or not axis.is_simple
        ):
            continue
        width = carriageway_width(tags)
        ends = shapely.points(np.asarray(axis.coords)[[0, -1]])
        if not shapely.dwithin(ends, rim, width / 2).all():
            continue
        span = axis.intersection(footprint)
        if span.geom_type != "LineString" or span.length <= 2 * width:
            continue
        core = substring(axis, width, axis.length - width)
        if not interior.covers(route_area(core, width)):
            continue
        paving = route_area(span, width).intersection(footprint)
        if (
            paving.intersection(occupied.buffer(-ROAD_AXIS_SNAP_M)).area
            > ROAD_AXIS_SNAP_M**2
        ):
            continue
        occupied = occupied.union(paving)
        yield span, id(axis), tags, width


def _route_key(tags):
    return tags.get("id"), tags.get("layer", 1), tags["class"]


def fit_viaduct(
    footprint,
    layer,
    upper,
    lower,
    water,
    height,
    rail_courses=None,
    *,
    wet_piers=False,
    visible_routes=None,
):
    along, start, stop = footprint_axis(footprint)
    length = stop - start
    tracks = viaduct_tracks(footprint, layer, along, upper, rail_courses)
    carried, shared = _viaduct_carriageways(
        footprint, layer, along, length, upper, tracks
    )
    if not carried:
        return None
    mouths = carried_road_ends(upper, carried)
    nearby = list(clearance_surfaces(footprint, lower, mouths))
    obstacles = [
        (xy, clearance) for _, xy, clearance in nearby if clearance is not None
    ]
    if not obstacles:
        return None
    # Anchor the slope at the extremities of the mapped carriageways.
    points = np.concatenate(
        [shapely.get_coordinates(line) for line, _, _, _ in carried]
    )
    stations = points @ along
    stops = [stations.argmin(), stations.argmax()]
    run = np.ptp(stations[stops])
    if run < 0.75 * length:
        return None
    end_heights = height(points[stops])
    if not np.isfinite(end_heights).all():
        return None
    grade = float(np.diff(end_heights)[0] / run)
    if abs(grade) > 0.06:
        return None
    centre = shapely.get_coordinates(footprint.representative_point())[0]
    origin = centre + (start - centre @ along) * along
    requirements = [
        height(xy) + clearance - ((xy - origin) @ along) * grade
        for xy, clearance in obstacles
    ]
    wet = clip_route_areas((water,), footprint)
    if wet.area:
        xy = shapely.get_coordinates(shapely.segmentize(wet, 2.0))
        requirements.append(height(xy) - ((xy - origin) @ along) * grade)
    required = np.concatenate(requirements)
    if not np.isfinite(required).all():
        return None
    lift = float(required.max())
    pavement = shapely.union_all(
        [route_area(line, width) for line, _, _, width in carried]
    ).intersection(footprint)
    lane_space = (
        shapely.union_all(
            [route_area(line, carriageway_width(tags)) for line, _, tags, _ in carried]
        ).intersection(footprint)
        if tracks
        else shapely.Polygon()
    )
    walks, walk_materials = _carried_walks(footprint, along, upper, layer, lane_space)
    occupied = shapely.union_all(
        [
            pavement,
            *(area for _, area in walks),
            *(route_area(track.axis, BALLAST_WIDTH) for track in tracks),
        ]
    )
    additional = tuple(
        _contained_carriageways(footprint, layer, upper, carried, occupied)
    )
    if additional:
        carried = (*carried, *additional)
        added = shapely.union_all(
            [route_area(axis, width) for axis, _, _, width in additional]
        ).intersection(footprint)
        pavement = pavement.union(added)
        if tracks:
            lane_space = lane_space.union(added)
    owners = {key for _, key, _, _ in carried}
    if visible_routes is not None:
        assigned = {_route_key(tags) for _, _, tags, _ in carried}
        surfaced = pavement.buffer(ROAD_AXIS_SNAP_M)
        local = (
            (axis, tags)
            for axis, tags in visible_routes
            if _route_key(tags) in assigned
        )
        for axis, _ in local:
            fragments = shapely.get_parts(axis.intersection(footprint))
            if any(
                part.geom_type == "LineString"
                and part.length > ROAD_AXIS_SNAP_M
                and surfaced.covers(part)
                for part in fragments
            ):
                owners.add(id(axis))
        local_walks, local_materials = _carried_walks(
            footprint, along, visible_routes, layer, lane_space
        )
        walks = (*walks, *local_walks)
        walk_materials = (*walk_materials, *local_materials)
    protected = [area for area, _, _ in nearby]
    if not wet_piers:
        protected.append(wet)
    deck = Viaduct(
        footprint,
        pavement,
        layer,
        frozenset(owners),
        shapely.union_all(protected),
        origin,
        along,
        length,
        lift + SLAB_DEPTH + 0.15,
        grade,
        walks,
        tracks=tracks,
        lane_space=lane_space,
        road_paint=_viaduct_road_paint(carried, upper, pavement, lane_space),
        walk_materials=walk_materials,
        shared_road_sources=frozenset(tags["id"] for _, _, tags, _ in shared),
        carriageway_uses=frozenset(
            (tags["class"], tags.get("layer", 1)) for _, _, tags, _ in carried
        ),
    )
    return _seat_light_rail(deck, upper, carried)


def _viaduct_road_paint(rows, routes, pavement, lanes, *, origin=None):
    uses_lane_space = not lanes.is_empty
    widths = {
        key: carriageway_width(tags) if uses_lane_space else width
        for _, key, tags, width in rows
    }
    return network_lane_paint(
        (
            (axis, tags, widths[key])
            for axis, tags in routes
            if (key := id(axis)) in widths
        ),
        lanes if uses_lane_space else pavement,
        edge_lines=True,
        origin=origin,
    )


def _cover_piers(footprint, along, forbidden):
    clear = footprint.buffer(-PIER_RADIUS_M).difference(forbidden.buffer(PIER_RADIUS_M))
    if clear.is_empty:
        return None
    shapely.prepare(clear)
    frame = np.stack((along, along[::-1] * [-1, 1]))
    bounds = shapely.get_coordinates(footprint) @ frame.T
    low, high = bounds.min(axis=0), bounds.max(axis=0)
    for pitch in COVER_PIER_SPAN_M / np.array([1.8, 3.0]):
        dims = [
            np.arange(a + pitch / 2, b, pitch)
            if b - a > pitch
            else np.array([(a + b) / 2])
            for a, b in zip(low, high, strict=True)
        ]
        east, north = np.meshgrid(*dims)
        east[1::2] += pitch / 2
        xy = np.column_stack((east.ravel(), north.ravel())) @ frame
        centres = xy[shapely.intersects_xy(clear, *xy.T)]
        points = shapely.points(centres)
        reached = shapely.union_all(
            shapely.buffer(points, COVER_PIER_SPAN_M, quad_segs=8)
        )
        if reached.covers(footprint):
            return tuple(
                zip(
                    centres,
                    shapely.buffer(points, PIER_RADIUS_M, quad_segs=2),
                    strict=True,
                )
            )
    return None


def _cover_plane(corridors, support_points, origin, along, height):
    sites = np.concatenate([support_points, *(xy for _, xy, _ in corridors)])
    required = np.concatenate(
        [
            height(support_points),
            *(
                height(xy) + clearance + COVER_PROFILE_ALLOWANCE_M
                for _, xy, clearance in corridors
            ),
        ]
    )
    if not np.isfinite(required).all():
        return None
    across = along[::-1] * [-1, 1]
    rows = np.c_[np.ones(len(sites)), (sites - origin) @ np.stack((along, across)).T]
    # The inscribed slope polygon bounds grade in every direction across the deck.
    angles = np.arange(16) * (2 * np.pi / 16)
    slopes = np.c_[np.zeros(len(angles)), np.cos(angles), np.sin(angles)]
    grade_limit = MAX_WALKABLE_COVER_GRADE * np.cos(np.pi / 16)
    fit = linprog(
        (1.0, 0.0, 0.0),
        A_ub=np.vstack((-rows, slopes)),
        b_ub=np.r_[-required, np.full(len(angles), grade_limit)],
        bounds=[(None, None)] * 3,
        method="highs",
    )
    if not fit.success or np.min(rows @ fit.x - required) < -1e-7:
        return None
    return float(fit.x[0] + SLAB_DEPTH), float(fit.x[1]), float(fit.x[2])


def _fit_rail_cover(footprint, layer, upper, lower, blocked, height, rail_courses):
    if any(
        tags.get("layer", 1) == layer
        and tags["class"] != "path"
        and line.intersection(footprint).length > 1e-5
        for line, tags in upper
    ):
        return None
    if not any(
        tags["class"] in {"rail", "transit"} and line.crosses(footprint)
        for line, tags in lower
    ):
        return None
    along, start, stop = footprint_axis(footprint)
    corridors = list(clearance_surfaces(footprint, lower))
    lower_routes = shapely.union_all([area for area, _, _ in corridors])
    supports = _cover_piers(footprint, along, lower_routes.union(blocked))
    if supports is None:
        return None
    origin = np.asarray(footprint.centroid.coords[0])
    support_points = np.asarray([point for point, _ in supports])
    plane = _cover_plane(corridors, support_points, origin, along, height)
    if plane is None:
        return None
    elevation, grade, cross_grade = plane
    paths = tuple(
        (id(line), area, _deck_path_material(tags))
        for line, tags in upper
        if tags["class"] == "path"
        and tags.get("layer", 1) == layer
        and (area := route_area(line, path_width(tags)).intersection(footprint)).area
        > 0
    )
    tracks = ()
    if layer > 1 and not paths:
        carried_layer = layer - 1
        tracks = tuple(
            replace(track, source_parts=((track.axis, carried_layer),))
            for track in viaduct_tracks(
                footprint, carried_layer, along, upper, rail_courses
            )
            if np.ptp(shapely.get_coordinates(track.axis) @ along)
            >= 0.75 * (stop - start)
        )
    return Viaduct(
        footprint,
        shapely.Polygon(),
        layer,
        frozenset(),
        lower_routes,
        origin,
        along,
        stop - start,
        elevation,
        grade,
        tuple((key, area) for key, area, _ in paths),
        supports,
        cross_grade,
        tracks=tracks,
        walk_materials=tuple((key, material) for key, _, material in paths),
    )


def _carried_pavement(rows, footprint):
    widths = defaultdict(list)
    for line, _, tags, _ in rows:
        widths[carriageway_width(tags)].append(line)
    return clip_route_areas(
        [
            route_area(shapely.line_merge(shapely.MultiLineString(axes)), width)
            for width, axes in widths.items()
        ],
        footprint,
    )


def _stacked_surfaces(footprint, direction, upper):
    lanes = defaultdict(list)
    for row in carried_routes(
        footprint,
        direction,
        ((line, tags) for line, tags in upper if tags["class"] != "path"),
    ):
        lanes[row[2].get("layer", 1)].append(row)
    return {
        level: (rows, _carried_pavement(rows, footprint))
        for level, rows in lanes.items()
    }


def _fit_stacked_crossing(
    footprint,
    layer,
    upper,
    lower,
    water,
    ferries,
    height,
    domain,
    minimum_soffit,
    rail_courses,
    deck_plane=None,
    paint_origin=None,
    deck_grade=None,
    visible_routes=None,
):
    local = footprint.intersection(domain)
    evidenced_stack = np.isfinite(minimum_soffit)
    fit_area = local if visible_routes is None else footprint
    wet = fit_area.intersection(water)
    if wet.area <= 1e-6 and not evidenced_stack:
        return ()
    direction, first, last = footprint_axis(footprint)
    levels = _stacked_surfaces(footprint, direction, upper)
    above = layer + 1
    shared_area = local if evidenced_stack else wet
    visible_lanes = {
        level: pavement.intersection(shared_area)
        for level, (_, pavement) in levels.items()
    }
    present = {level for level, area in visible_lanes.items() if area.area > 1e-6}
    if not {layer, above}.issubset(present):
        return ()
    bottom_lane, top_lane = visible_lanes[layer], visible_lanes[above]
    shared = bottom_lane.intersection(top_lane)
    if not evidenced_stack and (
        present != {layer, above}
        or shared.area <= 1e-6
        or shared.area < 0.15 * min(bottom_lane.area, top_lane.area)
    ):
        return ()
    length = last - first
    origin = np.asarray(footprint.centroid.coords[0])
    origin += (first - origin @ direction) * direction
    waterway = footprint.intersection(water)
    tracks = tuple(
        track
        for track in viaduct_tracks(footprint, layer, direction, upper, rail_courses)
        if evidenced_stack
        or track.axis.intersection(waterway).length >= 2 * BALLAST_WIDTH
    )
    separation = _stack_clearance(tracks)
    transverse = direction[::-1] * [-1, 1]
    ferry_parts = tuple(
        part
        for route in ferries
        for part in shapely.get_parts(route.intersection(waterway))
        if part.geom_type == "LineString" and not part.is_empty
    )
    obstacles = clearance_surfaces(fit_area, lower)
    base = _stacked_deck_base(
        origin,
        wet,
        fit_area,
        transverse,
        ferry_parts,
        height,
        minimum_soffit,
        obstacles,
        deck_plane,
        deck_grade,
    )
    if base is None:
        return ()
    gradient = np.zeros(2) if deck_plane is None else deck_plane[1]
    drawn_routes = upper if visible_routes is None else visible_routes
    if visible_routes is not None:
        levels = _stacked_surfaces(footprint, direction, drawn_routes)
    result = []
    for level, lift in ((layer, 0.0), (above, separation)):
        rows, pavement = levels.get(level, ((), shapely.Polygon()))
        walks, walk_materials = _carried_walks(
            footprint, direction, drawn_routes, level, pavement
        )
        result.append(
            Viaduct(
                footprint,
                pavement,
                level,
                frozenset(key for _, key, _, _ in rows),
                local,
                origin,
                direction,
                length,
                base + lift,
                float(gradient @ direction),
                walks,
                supports=(),
                cross_grade=float(gradient @ transverse),
                tracks=tracks if level == layer else (),
                lane_space=pavement,
                road_paint=_viaduct_road_paint(
                    rows, drawn_routes, pavement, pavement, origin=paint_origin
                ),
                stack_spacing=lift,
                prescribed_profile=deck_plane is not None,
                deck_grade=deck_grade,
                walk_materials=walk_materials,
                water_crossing=waterway,
                stack_footprint=footprint,
            )
        )
    return tuple(result)


def _stacked_deck_base(
    origin, wet, local, transverse, ferries, height, minimum, obstacles, plane, grade
):
    wet_samples = shapely.get_coordinates(shapely.segmentize(wet, 8.0))
    if plane is not None:
        intercept, gradient = plane

        def underside(points):
            elevation = intercept + points @ gradient - SLAB_DEPTH
            return elevation if grade is None else elevation + grade.height(points)

        demands = [*obstacles]
        if len(wet_samples):
            demands.append((wet, wet_samples, WATERWAY_HEADROOM_M))
        for _, points, clearance in demands:
            if not np.all(underside(points) >= height(points) + clearance - 1e-6):
                return None
        navigation = shapely.get_coordinates(shapely.segmentize(ferries, 2.0))
        clearance = (
            minimum if grade is None else grade.navigation_minimum(navigation, minimum)
        )
        if len(navigation) and np.any(underside(navigation) < clearance - 1e-6):
            return None
        return intercept + origin @ gradient
    samples = (
        wet_samples
        if len(wet_samples)
        else shapely.get_coordinates(shapely.segmentize(local, 8.0))
    )
    elevations = height(samples)
    if not len(elevations) or not np.isfinite(elevations).all():
        return None
    ferry_widths = (
        np.ptp(shapely.get_coordinates(part) @ transverse) for part in ferries
    )
    air_draft = (
        max(WATERWAY_HEADROOM_M, max(ferry_widths, default=0.0))
        if len(wet_samples)
        else 0.0
    )
    low = max(float(elevations.max() + air_draft), minimum)
    for _, points, clearance in obstacles:
        z = height(points)
        if not np.isfinite(z).all():
            return None
        low = max(low, float(z.max() + clearance))
    return low + SLAB_DEPTH + 0.15


def _shared_bridge_outlines(outlines, domain, designs):
    memberships = {
        identifier: owner
        for owner, design in designs.items()
        for identifier in (
            owner,
            *(item.outline_id for item in design.concrete_approaches),
        )
    }
    linked = {
        entry: owner
        for owner, design in designs.items()
        for entry in design.connected_decks
    }
    approaches = {
        key: profile.start_approach
        for design in designs.values()
        for key, profile in design.stayed_decks
        if profile.start_approach
    }
    search = (
        domain.buffer(max(approaches.values()), quad_segs=1) if approaches else domain
    )
    grouped = defaultdict(list)
    for layer, identifier, shape in mapped_bridge_outlines(outlines, search):
        if not shape.intersects(domain) and not (
            identifier in approaches and shape.dwithin(domain, approaches[identifier])
        ):
            continue
        owner = linked.get((identifier, layer), memberships.get(identifier))
        if owner is None:
            yield layer, identifier, shape, None, (), ()
        else:
            lower = designs[owner].lower_deck_layer
            grouped[layer if lower is None else lower, owner].append(
                (identifier, shape)
            )
    for (layer, owner), members in grouped.items():
        design = designs[owner]
        for shape in polygons(shapely.union_all([part for _, part in members])):
            pieces = defaultdict(list)
            for identifier, part in members:
                if shape.covers(part.representative_point()):
                    pieces[identifier].append(part)
            spans = tuple(
                (item, shapely.union_all(pieces[item.outline_id]))
                for item in design.concrete_approaches
                if item.outline_id in pieces
            )
            stayed = tuple(
                (profile, shapely.union_all(pieces[key]))
                for key, profile in design.stayed_decks
                if key in pieces
            )
            yield (
                layer,
                owner if owner in pieces else next(iter(pieces)),
                shape,
                design,
                spans,
                stayed,
            )


def _stayed_approaches(stayed, features, domain, project):
    if project is None:
        return
    for design, span in stayed:
        if not design.start_approach or not domain.dwithin(
            shapely.Point(project(*design.axis[0])),
            design.start_approach + design.deck_width / 2,
        ):
            continue
        roads = [
            geom
            for name, geom, tags in features
            if name == "transportation"
            and tags.get("class") == "motorway"
            and tags.get("brunnel") == "bridge"
            and geom.geom_type == "LineString"
            and geom.dwithin(span, design.start_approach)
        ]
        fit = concrete_start_approach(design, span, project, roads)
        if fit is None or not fit[0].intersects(domain):
            continue
        area, run = fit
        start, end = np.asarray(design.axis)
        pier = start - (end - start) * (0.72 * design.start_approach / run)
        yield ConcreteApproach(None, (tuple(pier),), 2.6), area


def _approach_road_levels(rows, all_features, approach, footprint, layer):
    if approach.is_empty:
        return rows
    ports = defaultdict(set)
    for name, axis, tags in all_features:
        if (
            name == "transportation"
            and tags.get("class") in ROAD_WIDTH
            and tags.get("brunnel") == "bridge"
            and tags.get("layer", 1) == layer
            and axis.geom_type == "LineString"
            and axis.intersection(footprint).length > 4
        ):
            for point in (axis.coords[0], axis.coords[-1]):
                if approach.dwithin(shapely.Point(point), 0.8):
                    ports[tags.get("class"), point].add(mapped_lane_count(tags))
    result = []
    for axis, tags in rows:
        if (
            tags.get("class") in ROAD_WIDTH
            and axis.geom_type == "LineString"
            and tags.get("layer", 1) == layer + 1
            and axis.intersection(approach).length > 4
            and axis.intersection(footprint).length < 0.8
        ):
            counts = ports.get((tags.get("class"), axis.coords[0]), set()).union(
                ports.get((tags.get("class"), axis.coords[-1]), ())
            )
            if counts:
                tags = tags | {"layer": layer}
                if len(counts) == 1 and not mapped_lane_count(tags):
                    (lanes,) = counts
                    if lanes:
                        tags["lanes"] = lanes
        result.append((axis, tags))
    return result


def _approach_piers(spans, features, water, domain, layer, project):
    if not spans or project is None:
        return ()
    support_area = shapely.union_all([part for _, part in spans]).intersection(domain)
    radius = max(spec.pier_radius for spec, _ in spans)
    road_context = support_area.buffer(radius + max(ROAD_WIDTH.values()) / 2)
    blocked = shapely.union_all(
        [
            water,
            *(
                shapely.make_valid(shape)
                if name == "building"
                else route_area(
                    shape,
                    carriageway_width(tags) if tags.get("class") in ROAD_WIDTH else 4.0,
                )
                for name, shape, tags in features
                if shape.intersects(road_context)
                and (
                    name == "building"
                    or (
                        name == "transportation"
                        and shape.geom_type.endswith("LineString")
                        and tags.get("layer", 0) < layer
                        and tags.get("brunnel") != "tunnel"
                        and tags.get("class") in (*ROAD_WIDTH, "rail", "transit")
                    )
                )
            ),
        ]
    )
    return tuple(
        (point, column)
        for spec, shape in spans
        for point in project(*np.asarray(spec.pier_positions).T)
        if (
            column := shapely.Point(point).buffer(spec.pier_radius, quad_segs=2)
        ).intersects(domain)
        and shape.covers(column)
        and not blocked.intersects(column)
    )


def _bridge_outlines(features):
    return [
        (geom, tags)
        for name, geom, tags in features
        if name == "transportation"
        and tags.get("brunnel") == "bridge"
        and tags.get("class") == "bridge"
        and geom.geom_type.endswith("Polygon")
    ]


def _viaduct_routes(features, domain):
    upper, lower, by_layer = [], [], {}
    ferries = []
    water = shapely.union_all(
        [shapely.make_valid(geom) for name, geom, _ in features if name == "water"]
    )
    for name, geom, tags in features:
        if name != "transportation" or not geom.intersects(domain):
            continue
        kind = tags.get("class")
        if kind == "ferry":
            ferries.append(geom)
        if tags.get("brunnel") == "bridge":
            if geom.geom_type.endswith("LineString"):
                by_layer.setdefault(tags.get("layer", 1), []).append(geom)
                if kind in ROAD_WIDTH or kind in {"rail", "transit"}:
                    upper.append((geom, tags))
        elif (
            not tags.get("brunnel")
            and tags.get("layer", 0) == 0
            and (kind in ROAD_WIDTH or kind in {"rail", "transit"})
        ):
            lower.append((geom, tags))
    return upper, lower, by_layer, ferries, water


def local_viaducts(
    features,
    domain,
    height,
    *,
    lower_context=None,
    suspension_designs=None,
    datum=0.0,
    project=None,
    rail_courses=None,
    water_bridge_profiles=None,
    bridge_context=None,
):
    outlines = _bridge_outlines(features)
    steel_trusses = {
        tags["id"]
        for geom, tags in outlines
        if tags.get("bridge:structure") == "truss"
        and tags.get("material") in {"steel", "metal"}
        and tags.get("id") is not None
        and geom.intersects(domain)
    }
    identifiers = {tags["id"] for _, tags in outlines if tags.get("id") is not None}
    support = bridge_context() if identifiers and bridge_context is not None else ()
    support_outlines = [
        (geom, tags)
        for geom, tags in _bridge_outlines(support)
        if tags.get("id") in identifiers
    ]
    context_outlines = defaultdict(list)
    if support:
        for level, identifier, shape in mapped_bridge_outlines(
            [*outlines, *support_outlines], domain
        ):
            if identifier is not None:
                context_outlines[level, identifier].append(shape)
        context_index = shapely.STRtree([geom for _, geom, _ in support])
        outlines.extend(
            (geom, tags)
            for geom, tags in support_outlines
            if tags.get("id") in steel_trusses
        )
    local_routes = _viaduct_routes(features, domain)
    candidate_decks = []
    covers = None
    road_axes = None
    tracks = rail_courses() if rail_courses is not None and outlines else None
    for layer, identifier, footprint, design, spans, stayed in _shared_bridge_outlines(
        outlines, domain, suspension_designs or {}
    ):
        steel_truss = identifier in steel_trusses
        fit_features, fit_domain = features, domain
        routes = local_routes
        if steel_truss and support:
            fit_features = support
            fit_domain = footprint.envelope.buffer(
                max(ROAD_WIDTH.values()), join_style="mitre"
            )
            routes = _viaduct_routes(fit_features, fit_domain)
        upper, lower, by_layer, ferries, water = routes
        approach_spans = tuple(
            _stayed_approaches(stayed, fit_features, fit_domain, project)
        )
        stayed_approach = shapely.union_all([area for _, area in approach_spans])
        upper = _approach_road_levels(
            upper, fit_features, stayed_approach, footprint, layer
        )
        extended = footprint.union(stayed_approach) if approach_spans else footprint
        minimum_soffit = design.underside_elevation - datum if design else -np.inf
        paint_origin = (
            shapely.Point(project(*design.paint_origin))
            if design and design.paint_origin and project is not None
            else None
        )
        plane = suspension_deck_plane(design, project, datum)
        deck_grade = (
            fit_deck_grade(design.grade_control, project, datum, plane)
            if design is not None and design.grade_control is not None
            else None
        )
        if (
            deck_grade is not None
            and np.max(
                (shapely.get_coordinates(extended) - deck_grade.origin)
                @ deck_grade.direction
            )
            <= 0
        ):
            deck_grade = None
        stack = ()
        canonical = None
        if design is None and (components := context_outlines.get((layer, identifier))):
            span = max(components, key=lambda part: part.intersection(footprint).area)
            search = span.envelope.buffer(max(ROAD_WIDTH.values()), join_style="mitre")
            nearby = [support[i] for i in sorted(context_index.query(search))]
            span_routes = _viaduct_routes(nearby, search)
            carried, beneath, _, navigation, wet = span_routes
            stack = _fit_stacked_crossing(
                span,
                layer,
                carried,
                beneath,
                wet,
                navigation,
                height,
                domain,
                minimum_soffit,
                tracks,
                visible_routes=upper,
            )
            if not steel_truss:
                canonical = span, nearby, span_routes
        if not stack:
            stack = _fit_stacked_crossing(
                extended,
                layer,
                upper,
                lower,
                water,
                ferries,
                height,
                fit_domain,
                minimum_soffit,
                tracks,
                plane,
                paint_origin,
                deck_grade,
            )
        if stack:
            spans = (*spans, *approach_spans)
            supports = _approach_piers(spans, features, water, domain, layer, project)
            concrete = shapely.union_all([part for _, part in spans])
            candidate_decks.extend(
                replace(
                    deck,
                    outline_id=identifier,
                    concrete_approach=concrete,
                    supports=deck.supports if deck.stack_spacing else supports,
                    stayed_spans=stayed if deck.stack_spacing else (),
                    stayed_approach=stayed_approach,
                )
                for deck in stack
            )
            continue
        visible = None
        if canonical is not None:
            visible = upper
            footprint, fit_features, routes = canonical
            upper, lower, by_layer, ferries, water = routes
        if solve_water_span(footprint, by_layer.get(layer, ()), water, height) is None:
            if footprint.intersects(water):
                if fit_features is not features:
                    axes = bridge_routes(fit_features)[1]
                else:
                    if road_axes is None:
                        road_axes = bridge_routes(features)[1]
                    axes = road_axes
                if (
                    fit_joined_road_span(footprint, axes.get(layer, ()), water, height)
                    is not None
                ):
                    continue
            profile = (water_bridge_profiles or {}).get(identifier)
            wet_piers = (
                steel_truss
                and (profile is None or profile.navigation is None)
                and not any(route.intersects(footprint) for route in ferries)
            )
            deck = fit_viaduct(
                footprint,
                layer,
                upper,
                lower,
                water,
                height,
                tracks,
                wet_piers=wet_piers,
                visible_routes=visible,
            )
            if deck is None:
                if covers is None:
                    context = lower if lower_context is None else lower_context()
                    covers = tuple(context)
                blocked = shapely.union_all(
                    [
                        water,
                        *(
                            shapely.make_valid(shape)
                            for name, shape, _ in features
                            if name == "building" and shape.intersects(footprint)
                        ),
                    ]
                )
                deck = _fit_rail_cover(
                    footprint, layer, upper, covers, blocked, height, tracks
                )
            if deck is not None:
                aliases = (
                    {
                        id(axis)
                        for axis, tags in local_routes[0]
                        if tags.get("id") in deck.shared_road_sources
                        and axis.intersects(deck.pavement)
                    }
                    if deck.shared_road_sources
                    else frozenset()
                )
                candidate_decks.append(
                    replace(
                        deck,
                        outline_id=identifier,
                        steel_truss=steel_truss,
                        carriageways=deck.carriageways | aliases,
                    )
                )
    return join_bus_decks(
        candidate_decks,
        local_routes[0],
        viaduct_columns,
        lambda deck, extension: _deck_extension_clears(
            deck, extension, local_routes[1], local_routes[4], height
        ),
    )


def elevated_outline(geometry, layer, viaducts):
    return any(
        layer == deck.outline_layer
        and geometry.intersection(deck.footprint).area >= 0.8 * geometry.area
        for deck in viaducts
    )


def source_road_decks(decks, routes):
    claimed = defaultdict(list)
    for deck in decks:
        if isinstance(deck, Viaduct):
            for owner in deck.carriageways:
                claimed[owner].append(deck)
    result = {}
    for axis, tags in routes:
        owner = id(axis)
        if owner not in claimed:
            continue
        options = claimed[owner]
        layer = tags.get("layer", 1)
        exact = tuple(deck for deck in options if deck.carriageway_layer == layer)
        shared = tuple(
            deck for deck in options if tags.get("id") in deck.shared_road_sources
        )
        if exact or shared or len(options) == 1:
            result[owner] = exact or shared or tuple(options)
    return result


def _truss_pier_centres(deck, axes, side):
    relative = (shapely.get_coordinates(deck.footprint) - deck.origin) @ side
    limits = np.array([relative.min() - 1, relative.max() + 1])
    cuts = shapely.linestrings(axes[:, None, :] + limits[None, :, None] * side)
    sections = shapely.intersection(cuts, deck.footprint)
    simple = sections[shapely.get_type_id(sections) == 1]
    xy = shapely.line_interpolate_point(simple[:, None], [0.26, 0.74], normalized=True)
    return shapely.get_coordinates(xy)


def lift_road_viaduct(deck, area, rise_m, maximum_grade, *, fixed_contacts=()):
    if (
        deck.deck_grade is not None
        or deck.prescribed_profile
        or deck.pavement.is_empty
        or deck.tracks
        or deck.shore_approaches
        or deck.stack_spacing is not None
        or deck.steel_truss
        or deck.stayed_spans
    ):
        return None
    points = shapely.get_coordinates(deck.footprint.intersection(area))
    if not len(points):
        return None

    def stations(xy):
        return (xy - deck.origin) @ deck.direction

    limits = stations(points)
    footprint = stations(shapely.get_coordinates(deck.footprint))
    profile = fit_road_deck_lift(
        deck.origin,
        deck.direction,
        deck.gradient,
        (footprint.min(), footprint.max()),
        (limits.min(), limits.max()),
        rise_m,
        maximum_grade,
    )
    if profile is None:
        return None
    start, _, _, end = profile.stations
    for contact in fixed_contacts:
        reach = stations(shapely.get_coordinates(contact))
        if len(reach) and reach.min() < end and reach.max() > start:
            return None
    return replace(deck, deck_grade=profile)


def viaduct_columns(deck):
    if deck.supports is not None:
        yield from deck.supports
        return
    original = deck.footprint if deck.uncut_footprint is None else deck.uncut_footprint
    width = original.area / deck.length
    divisions = int(np.ceil(deck.length / max(24.0, 0.75 * width)))
    side = deck.direction[::-1] * [1, -1]
    stations = np.linspace(0, deck.length, divisions + 1)[1:-1]
    axes = deck.origin + stations[:, None] * deck.direction
    centres = (
        _truss_pier_centres(deck, axes, side)
        if deck.steel_truss
        else (
            axes[:, None, :] + np.array([-0.24, 0.24])[:, None] * width * side
        ).reshape(-1, 2)
    )
    for position in centres:
        column = shapely.Point(position).buffer(PIER_RADIUS_M, quad_segs=2)
        if deck.footprint.covers(column) and not deck.lower_routes.intersects(column):
            yield position, column


def _guard_openings(outline, deck, approaches, track_beds, joined_pavement=None):
    edges = np.asarray(outline.exterior.coords)
    direction = deck.direction
    stations = edges @ direction
    start, stop = stations.min(), stations.max()
    bands = min(outline.area / (2 * deck.length), deck.length / 4)
    delta = np.diff(edges, axis=0)
    transverse = abs(delta @ direction) < DECK_EDGE_ALIGNMENT * np.linalg.norm(
        delta, axis=1
    )
    at_start = np.maximum(stations[:-1], stations[1:]) <= start + bands
    at_stop = np.minimum(stations[:-1], stations[1:]) >= stop - bands
    mouths = tuple(
        shore.joins[-1] for shore in deck.shore_approaches if shore.crosses_deck
    )
    contacts = (*mouths, joined_pavement)
    joined = shapely.union_all(contacts).buffer(5e-6)
    ends = []
    for end in (at_start, at_stop):
        terminal = shapely.union_all(
            [
                shapely.LineString(edges[i : i + 2])
                for i in np.flatnonzero(transverse & end)
            ]
        )
        if terminal.intersection(joined).length <= 1e-5:
            ends.append(terminal)
            continue
        ports = deck.lane_space if not deck.lane_space.is_empty else deck.pavement
        carried = shapely.union_all([ports, track_beds, *contacts])
        clearance = GUARD_INSET_M + GUARD_POST_HALF_WIDTH_M
        ends.append(carried.buffer(clearance).intersection(terminal))
    return [
        *ends,
        *(a.mouth_edge for a in approaches),
        *(
            join
            for shore in deck.shore_approaches
            for join in (shore.joins[-1:] if shore.crosses_deck else shore.joins)
        ),
    ]


def _draw_shore(meshes, approach, pavement, walks, paint=None):
    vertices, faces = approach.top.vertices, approach.top.triangles
    walks = polygonal_area(walks.union(approach.walks))
    pavement = polygonal_area(pavement.union(approach.pavement))
    for material, positions, triangles in partition_triangles(
        vertices,
        faces,
        np.zeros(len(faces), dtype=int),
        {0: "bridge deck", 1: "paving", 2: "road"},
        {1: walks, 2: pavement},
    ):
        meshes.add(material, positions, triangles)
        if material == "road" and paint is not None:
            draw_projected_paint(meshes, shapely.get_parts(paint), positions, triangles)
    solid = approach.solid
    meshes.add("bridge deck", solid.vertices, solid.triangles[len(faces) :])
    walls = approach.retaining.reshape(-1, 3)
    faces = np.arange(len(walls)).reshape(-1, 4)[:, [0, 2, 1, 1, 2, 3]]
    if len(faces):
        meshes.add("retaining wall", walls, faces.reshape(-1, 3))
    if approach.guard_runs:
        retaining_edge_guards(meshes, approach.footprint, approach.guard_runs)


def draw_viaduct(
    meshes,
    deck,
    height,
    approaches=(),
    *,
    extent=None,
    stairs=(),
    lower=None,
    towers=(),
    water=None,
    footing=None,
    ground_minimum=None,
    rail_landings=(),
    joined_pavement=None,
    joined_walks=(),
    road_tunnels=(),
    guard_openings=(),
    shared_rail_tracks=(),
    bus_platforms=(),
    access_openings=None,
):
    if deck.supports is not None and extent is not None:
        target = meshes

        def add(material, vertices, faces):
            vertices, faces = crop_triangles(vertices, np.asarray(faces), extent.bounds)
            if len(faces):
                target.add(material, vertices, faces)

        meshes = SimpleNamespace(add=add)
    outline = shapely.orient_polygons(polygonal_area(deck.footprint))
    stairs = tuple(stairs)
    approaches = tuple(a for a in approaches if a.span is deck)
    pavement = shapely.union_all([deck.pavement, *(a.deck_contact for a in approaches)])
    if joined_pavement is not None:
        pavement = pavement.union(joined_pavement)
    if road_tunnels:
        pavement = shapely.union_all(
            [pavement, *(item.deck_pavement for item in road_tunnels)]
        )
    walks = shapely.union_all([area for _, area in deck.walks])
    materials = dict(deck.walk_materials)
    paths = defaultdict(list)
    for key, area in deck.walks:
        paths[materials.get(key, "paving")].append(area)
    walk_surfaces = tuple(
        (material, shapely.union_all(areas)) for material, areas in paths.items()
    )
    track_beds = draw_viaduct_tracks(
        meshes,
        deck,
        deck.lane_space.union(walks),
        extent,
        rail_landings,
        shared_rail_tracks,
    )
    paved = pavement.difference(walks.union(track_beds))
    paint = deck.road_paint
    if paint is not None and extent is not None:
        paint = paint.intersection(extent)
    flat = outline
    independent_guards = any(
        shore.guard_runs is not None and not shore.crosses_deck
        for shore in deck.shore_approaches
    )
    flat_deck = replace(deck, shore_approaches=()) if independent_guards else deck
    if road_tunnels:
        flat = flat.difference(
            shapely.union_all([item.deck_cut for item in road_tunnels])
        )
    guarded = outline
    if access_openings is not None:
        flat = flat.difference(access_openings)
        guarded = guarded.difference(access_openings)
    for shore in deck.shore_approaches:
        replaced = shore.replaced_surface
        shore_paint = (
            paint.intersection(shore.footprint if replaced is None else replaced)
            if paint is not None and not shore.crosses_deck
            else None
        )
        if shore.road_paint is not None:
            markings = (
                shore.road_paint.intersection(extent)
                if extent is not None
                else shore.road_paint
            )
            shore_paint = (
                markings if shore_paint is None else markings.union(shore_paint)
            )
        _draw_shore(meshes, shore, paved, walks, shore_paint)
        if shore.source_layer is not None:
            shore_outline = shapely.orient_polygons(shore.footprint)
            openings = shore.joins
            if shore.at_grade is not None:
                openings = (*openings, shore.at_grade)
            if shore.slab_depth < SLAB_DEPTH:
                span = (
                    SimpleNamespace(height=shore.heights)
                    if shore.crosses_deck
                    else deck
                )
                edge_girders(meshes, shore_outline, span, openings)
            else:
                edge_guards(
                    meshes,
                    shore_outline,
                    deck,
                    openings,
                    all_edges=True,
                    join_corners=True,
                    section_length=1.8,
                )
        owns_deck_edge = shore.guard_runs is not None and not shore.crosses_deck
        cut = polygonal_area(
            shore.footprint if replaced is None or owns_deck_edge else replaced
        )
        flat = polygonal_area(flat.difference(cut, grid_size=1e-6))
        if replaced is not None and not shore.crosses_deck:
            guarded = polygonal_area(guarded.difference(cut, grid_size=1e-6))
            if shore.guard_runs is None:
                unguarded = shore.earthworks.difference(shore.walks, grid_size=1e-6)
                guarded = polygonal_area(
                    guarded.union(shore.footprint.difference(unguarded), grid_size=1e-6)
                )
    columns = tuple(viaduct_columns(deck))
    bearings = tuple(area for _, area in columns)
    boarding = (
        shapely.union_all([platform.footprint for platform in bus_platforms])
        if bus_platforms
        else None
    )
    for piece in polygons(flat):
        recess = None
        if deck.stack_spacing is not None:
            recess = truss_floor_recesses(
                piece,
                deck,
                extent,
                SLAB_DEPTH,
                spacing=deck.stack_spacing or _stack_clearance(deck.tracks),
                bearings=bearings,
            )
        slab(
            meshes,
            "bridge deck",
            piece,
            flat_deck.height,
            SLAB_DEPTH,
            paved=paved,
            walk_surfaces=(*walk_surfaces, *joined_walks),
            paint=paint,
            span=deck.deck_grade,
            recess=recess,
            recess_thickness=SLAB_DEPTH / 2,
            top_holes=boarding,
        )
    for platform in bus_platforms:
        draw_elevated_platform(meshes, platform, deck.height, openings=access_openings)
    if deck.stack_spacing:
        open_sides = outline.difference(deck.concrete_approach)
        if deck.stayed_spans:
            open_sides = open_sides.difference(
                shapely.union_all([span for _, span in deck.stayed_spans])
            )
        if not open_sides.is_empty:
            draw_double_deck_truss(
                meshes, open_sides, deck, extent, SLAB_DEPTH, lower=lower
            )
        if lower is not None and not deck.concrete_approach.is_empty:
            rim = outline.boundary.intersection(deck.concrete_approach)
            if not deck.stayed_approach.is_empty:
                approach_rim = rim.intersection(deck.stayed_approach)
                draw_box_sides(
                    meshes,
                    deck,
                    lower,
                    longitudinal_edges(approach_rim, deck.direction),
                    "bridge structural concrete",
                )
                rim = rim.difference(deck.stayed_approach)
            draw_box_sides(meshes, deck, lower, rim, "bridge deck")
        draw_tower_truss(meshes, deck, towers, extent, carried_clearance(deck.tracks))
    follows_grade = any(
        shore.replaced_surface is not None and not shore.crosses_deck
        for shore in deck.shore_approaches
    )
    for piece in polygons(shapely.orient_polygons(guarded)):
        edge_guards(
            meshes,
            piece,
            flat_deck,
            [
                *_guard_openings(piece, deck, approaches, track_beds, joined_pavement),
                *deck.guard_contacts,
                *(a.mouth_edge for a in stairs),
                *guard_openings,
            ],
            all_edges=True,
            join_corners=True,
            section_length=1.8 if follows_grade or deck.deck_grade else None,
        )
    if deck.steel_truss:
        draw_through_truss(
            meshes,
            deck,
            (point for point, _ in columns),
            extent,
            carried_clearance(deck.tracks),
            SLAB_DEPTH,
            shapely.union_all([a.footprint for a in stairs]),
        )
    supports = (
        *((deck.soffit, *support) for support in columns),
        *(
            (shore.soffit, *support)
            for shore in deck.shore_approaches
            for support in shore.supports
        ),
    )
    for soffit, _, column in supports:
        if (
            deck.supports is not None
            and extent is not None
            and not extent.intersects(column)
        ):
            continue
        top = lambda xy, surface=soffit: surface(xy) + PIER_DECK_CONTACT_M
        if deck.steel_truss and footing is not None and column.intersects(water):
            draw_pier(meshes, column, top, footing)
            continue
        edge = shapely.get_coordinates(column)
        ground = (
            ground_minimum(column)
            if ground_minimum is not None
            else height(np.vstack((edge, column.centroid.coords))).min()
        )
        depth = float(top(edge).max() - ground)
        if np.isfinite(depth) and depth > PIER_DECK_CONTACT_M:
            slab(meshes, "bridge deck", column, top, depth + PIER_TERRAIN_EMBED_M)
