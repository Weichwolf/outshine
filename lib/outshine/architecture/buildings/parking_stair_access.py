"""Fit a public stair and gallery between a ground path and a building's parking level."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cache

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridges import cap_mesh, edge_guards, slab
from outshine.architecture.transport.parking_decks import AISLE_WIDTH_M
from outshine.architecture.transport.pedestrian_overpasses import (
    DECK_DEPTH_M,
    walking_deck_supports,
)
from outshine.architecture.transport.road_tunnels import wall_panels
from outshine.architecture.transport.route_class import route_directions
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.stair_guards import draw_stair_guards
from outshine.architecture.transport.stairs import (
    Stairway,
    draw_suspended_stair,
    fit_stairway_with_rest,
)
from outshine.architecture.transport.tunnel_lighting import (
    TunnelLuminaire,
    ceiling_luminaires,
    draw_tunnel_luminaires,
)
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    at_grade_width,
    indexed_surface_elevations,
    path_width,
    route_area,
)

from .building_form import BuildingForm
from .entrances import STREET_STOREY_M, WALK_MATERIALS
from .indoor_route import Corridor, draw_shaft_lining, fit_corridor, shaft_ceiling

LOWER_OVERLAP_M = 1.2
LANDING_DEPTH_M = 0.95
HEADROOM_M = 2.4
MAX_RISERS = 18
STAIR_LAMP_INTENSITY_CD = 460.0
DRIVE_LIGHT_REACH_M = 16.0


@dataclass(frozen=True, slots=True)
class RoutePart:
    owner: int
    geometry: shapely.LineString
    layer: int
    width: float
    motor_directions: tuple[int, ...] = ()

    def from_port(self, port):
        return (
            self.geometry
            if _port(self.geometry.coords[0]) == port
            else shapely.reverse(self.geometry)
        )


@dataclass(frozen=True, slots=True)
class StairObservation:
    axis: shapely.LineString
    lower: shapely.LineString
    upper: shapely.LineString
    parking: shapely.LineString
    motor_directions: tuple[int, ...]
    outline: shapely.Polygon
    host: BuildingForm
    width: float
    claims: tuple[tuple[int, shapely.Geometry], ...]


@dataclass(frozen=True, slots=True)
class ParkingStairAccess:
    host: shapely.Polygon
    lower: Corridor
    lower_floor: shapely.Geometry
    stair: Stairway
    gallery: Corridor
    parking_axis: shapely.LineString
    motor_directions: tuple[int, ...]
    parking_floor: shapely.Geometry
    piers: tuple[tuple[shapely.Polygon, float], ...]
    claims: tuple[tuple[int, shapely.Geometry], ...]
    luminaires: tuple[TunnelLuminaire, ...]

    def height(self, xy):
        return np.full(len(xy), self.gallery.height)

    def light_drive_entries(self, entries, circuit=None):
        fixtures = list(self.luminaires)
        lit_area = self.parking_floor.buffer(-0.25)
        if circuit is None:
            lit_area = lit_area.intersection(
                shapely.union_all(list(entries)).buffer(DRIVE_LIGHT_REACH_M)
            )
            circuit = self.parking_axis
        else:
            fixtures = [
                lamp
                for lamp in fixtures
                if not circuit.dwithin(
                    shapely.Point(lamp.position[:2]), AISLE_WIDTH_M / 2
                )
            ]
        for part in shapely.get_parts(circuit.intersection(lit_area)):
            if part.geom_type != "LineString":
                continue
            for lamp in ceiling_luminaires(
                part, lambda xy: self.height(xy) + HEADROOM_M, spacing=6.0
            ):
                xy = np.asarray(lamp.position[:2])
                if all(
                    np.linalg.norm(xy - light.position[:2]) >= 2 for light in fixtures
                ):
                    fixtures.append(lamp)
        return replace(self, luminaires=tuple(fixtures))

    def clearance(self):
        floors = []
        for corridor in (self.lower, self.gallery):
            points, faces = cap_mesh(
                corridor.footprint, lambda xy, z=corridor.height: np.full(len(xy), z)
            )
            floors.append(points[faces])
        tread_xy = shapely.get_coordinates(self.stair.treads).reshape(-1, 5, 2)[:, :4]
        floor = np.dstack(
            (tread_xy, np.broadcast_to(self.stair.heights[:, None], tread_xy.shape[:2]))
        )
        floors.append(floor[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3, 3))
        points = np.concatenate(floors)
        points[:, :, 2] -= DECK_DEPTH_M
        return ClearanceCut(points, HEADROOM_M + DECK_DEPTH_M)


def _port(xy):
    return tuple(np.round(xy, 6))


def _observation_ports(features, extent):
    flights, outlines = [], []
    ground, elevated, parking = defaultdict(list), defaultdict(list), defaultdict(list)
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            continue
        if tags.get("class") == "bridge" and tags.get("brunnel") == "bridge":
            outlines.extend(
                (id(geometry), part)
                for part in polygons(geometry)
                if extent.covers(part)
            )
            continue
        layer = tags.get("layer", 0)
        path = tags.get("class") == "path" and tags.get("subclass") in {
            "steps",
            "footway",
            "pedestrian",
            "path",
        }
        aisle = (
            tags.get("service") == "parking_aisle" and tags.get("brunnel") == "bridge"
        )
        if (
            not (path or aisle)
            or not geometry.geom_type.endswith("LineString")
            or tags.get("indoor")
            or tags.get("level")
        ):
            continue
        for part in shapely.get_parts(geometry):
            if not extent.covers(part) or part.length < LOWER_OVERLAP_M:
                continue
            item = RoutePart(id(geometry), part, layer, path_width(tags))
            if aisle and part.is_ring:
                if not any(
                    tags.get(mode) in NON_PUBLIC
                    for mode in ("motor_vehicle", "motorcar")
                ):
                    item = replace(item, motor_directions=route_directions(tags))
                for coord in part.coords[:-1]:
                    parking[_port(coord)].append(item)
            elif (
                path
                and tags.get("subclass") == "steps"
                and not tags.get("brunnel")
                and layer > 0
                and len(part.coords) == 2
            ):
                flights.append(item)
            elif path and tags.get("subclass") != "steps" and not tags.get("brunnel"):
                if layer > 0:
                    for coord in (part.coords[0], part.coords[-1]):
                        elevated[(_port(coord), layer)].append(item)
                elif at_grade_width(tags) is not None:
                    for coord in (part.coords[0], part.coords[-1]):
                        ground[_port(coord)].append(item)
    return flights, outlines, ground, elevated, parking


def _access_routes(features, extent, forms):
    flights, outlines, ground, elevated, parking = _observation_ports(features, extent)
    if not flights or not outlines:
        return
    host_index = shapely.STRtree([form.polygon for form in forms])
    outline_index = shapely.STRtree([area for _, area in outlines])
    for item in sorted(
        flights, key=lambda row: (row.layer, shapely.normalize(row.geometry).wkb)
    ):
        a, b = map(_port, item.geometry.coords)
        choices = [
            (low, high)
            for low, high in ((a, b), (b, a))
            if ground[low] and elevated[(high, item.layer)]
        ]
        if len(choices) != 1:
            continue
        low, high = choices[0]
        lower, upper = ground[low], elevated[(high, item.layer)]
        if len(lower) != 1 or len(upper) != 1:
            continue
        source_low, source_high = lower[0], upper[0]
        walk = source_high.from_port(high)
        receivers = parking[_port(walk.coords[-1])]
        receivers = [part for part in receivers if part.layer in (0, item.layer)]
        bridges = outline_index.query(shapely.Point(high), "covered_by")
        if len(receivers) != 1 or len(bridges) != 1:
            continue
        receiver = receivers[0]
        owners = host_index.query(receiver.geometry, "covered_by")
        if len(owners) != 1:
            continue
        host = forms[owners[0]]
        if (
            host.station
            or host.passages
            or host.foundation is None
            or host.polygon.boundary.distance(shapely.Point(low)) > 0.10
        ):
            continue
        owner, outline = outlines[bridges[0]]
        claims = (
            (item.owner, item.geometry),
            (source_high.owner, source_high.geometry),
            (receiver.owner, receiver.geometry),
            (owner, outline),
        )
        yield StairObservation(
            item.from_port(low),
            source_low.from_port(low),
            walk,
            receiver.geometry,
            receiver.motor_directions,
            outline,
            host,
            min(item.width, source_low.width, source_high.width),
            claims,
        )


def _ground_height(world, points):
    elevations = []
    for material in WALK_MATERIALS:
        pavement = world.ground_pavement(material)
        if len(pavement[1]):
            elevations.append(indexed_surface_elevations(pavement)(points))
    return (
        np.maximum.reduce(elevations) if elevations else np.full(len(points), -np.inf)
    )


def _access_luminaires(stair, parking_path, parking_floor, gallery):
    stations = stair.sections.mean(axis=1)
    line = shapely.LineString(stations)
    distances = np.r_[0, np.linalg.norm(np.diff(stations, axis=0), axis=1).cumsum()]
    ceiling = shaft_ceiling(stair, HEADROOM_M)
    roof = lambda xy: np.interp(
        shapely.line_locate_point(line, shapely.points(xy)), distances, ceiling
    )
    fixtures = list(ceiling_luminaires(line, roof, spacing=4.5))
    arm = min(3.0, parking_path.length / 2)
    station = parking_path.project(shapely.Point(gallery.path.coords[-1]))
    start = np.clip(station - arm, 0.0, parking_path.length - 2 * arm)
    access_light = substring(parking_path, start, start + 2 * arm)
    roof = lambda xy: np.full(len(xy), gallery.height + HEADROOM_M)
    for part in shapely.get_parts(access_light.intersection(parking_floor)):
        if part.geom_type == "LineString":
            fixtures.extend(ceiling_luminaires(part, roof, spacing=6.0))
    return tuple(fixtures)


def _fit_access(observation, world, extent, wall_ground, occupied, forbidden):
    axis, host, width = observation.axis, observation.host, observation.width
    ground_path = substring(observation.lower, 0, LOWER_OVERLAP_M)
    portal = np.asarray(ground_path.coords[-1])
    near = np.asarray(ground_path.coords[-2])
    side = (portal - near)[::-1] * [1, -1]
    half = width / 2 - CONTACT_TOLERANCE_M
    points = portal + np.linspace(-half, half, 9)[:, None] * side / np.linalg.norm(side)
    heights = _ground_height(world, points)
    if not np.isfinite(heights).all() or np.ptp(heights) > CONTACT_TOLERANCE_M:
        return None
    bottom, top = float(heights.max()), host.bottom + STREET_STOREY_M
    if top <= bottom or host.top < top + HEADROOM_M:
        return None
    run = 2 * LOWER_OVERLAP_M + (top - bottom) * (0.31 / 0.16)
    if axis.length <= LANDING_DEPTH_M + run:
        return None
    stair = fit_stairway_with_rest(
        substring(axis, LANDING_DEPTH_M, LANDING_DEPTH_M + run),
        width,
        bottom,
        top,
        "paving",
        rest_depth=LOWER_OVERLAP_M,
        max_risers=MAX_RISERS,
    )
    if stair is None or not host.polygon.buffer(CONTACT_TOLERANCE_M).covers(
        stair.footprint
    ):
        return None
    low = np.vstack(
        (
            shapely.get_coordinates(ground_path)[::-1][:-1],
            shapely.get_coordinates(substring(axis, 0, LANDING_DEPTH_M)),
        )
    )
    lower = fit_corridor(low, width, bottom, stair.ports[0].edge, departure=False)
    high = np.vstack(
        (
            shapely.get_coordinates(
                substring(axis, LANDING_DEPTH_M + run, axis.length)
            ),
            np.asarray(observation.upper.coords)[1:],
        )
    )
    gallery = fit_corridor(high, width, top, stair.ports[1].edge, departure=True)
    if lower is None or gallery is None:
        return None
    region = shapely.union_all([lower.footprint, stair.footprint, gallery.footprint])
    if not extent.covers(region) or region.intersection(occupied).area > 1e-6:
        return None
    exposed = gallery.footprint.difference(host.polygon)
    allowed = observation.outline.union(
        observation.upper.buffer(width / 2 + 0.05, join_style="mitre")
    )
    if (
        exposed.difference(allowed).area > 1e-6
        or region.intersection(forbidden).area > 1e-6
    ):
        return None
    foot = wall_ground.open_floor(lower.footprint, points[0], bottom, np.zeros(2))
    if foot is None:
        return None
    parking_floor = (
        shapely.Polygon(observation.parking)
        .buffer(width, join_style="mitre")
        .intersection(host.polygon.buffer(-0.12))
    )
    if (
        not parking_floor.covers(gallery.ports[-1])
        or parking_floor.intersection(occupied).area > 1e-6
    ):
        return None
    piers = []
    for path in shapely.get_parts(gallery.path.difference(host.polygon)):
        if path.geom_type != "LineString":
            continue
        supports = walking_deck_supports(path, exposed, forbidden)
        if not supports:
            return None
        for _, pier in supports:
            base = wall_ground.minimum(pier)
            if not np.isfinite(base) or top - DECK_DEPTH_M <= base:
                return None
            piers.append((pier, base))
    if not piers:
        return None
    return ParkingStairAccess(
        host.polygon,
        lower,
        foot,
        stair,
        gallery,
        observation.parking,
        observation.motor_directions,
        parking_floor,
        tuple(piers),
        observation.claims,
        _access_luminaires(stair, observation.parking, parking_floor, gallery),
    )


def plan_parking_stair_access(
    features, extent, forms, world, wall_ground, water, reservations
):
    if wall_ground is None or not forms:
        return ()
    result = []
    previous = shapely.Polygon()

    @cache
    def forbidden():
        return shapely.union_all([water, world.support.road_footprint, *reservations])

    for observation in _access_routes(features, extent, forms):
        host = observation.host
        occupied = shapely.union_all(
            [previous, *(other.polygon for other in forms if other is not host)]
        )
        if (
            plan := _fit_access(
                observation, world, extent, wall_ground, occupied, forbidden()
            )
        ) is not None:
            result.append(plan)
            previous = shapely.union_all(
                [
                    previous,
                    plan.lower.footprint,
                    plan.stair.footprint,
                    plan.gallery.footprint,
                    plan.parking_floor,
                ]
            )
    return tuple(result)


def draw_parking_stair_access(
    meshes, plan, *, road_landings=(), road_openings=(), circulation=None
):
    for part in polygons(plan.lower_floor):
        slab(
            meshes,
            "paving",
            part,
            lambda xy: np.full(len(xy), plan.lower.height),
            DECK_DEPTH_M,
        )
    draw_suspended_stair(meshes, plan.stair, DECK_DEPTH_M)
    draw_stair_guards(meshes, (plan.stair,), (plan.lower, plan.gallery))
    draw_shaft_lining(
        meshes, plan.stair, plan.stair.sections, HEADROOM_M, wall="interior plaster"
    )
    entry = plan.lower.footprint.intersection(plan.host)
    ends = plan.host.boundary.union(plan.lower.ports[-1]).buffer(CONTACT_TOLERANCE_M)
    ceiling = plan.lower.height + HEADROOM_M
    for part in polygons(entry):
        slab(
            meshes,
            "bridge structural concrete",
            part,
            lambda xy: np.full(len(xy), ceiling + DECK_DEPTH_M),
            DECK_DEPTH_M,
        )
        for edge in shapely.get_parts(part.boundary.difference(ends)):
            if edge.geom_type == "LineString":
                xy = np.asarray(edge.coords)
                ends_xy = np.stack((xy[:-1], xy[1:]), axis=1)
                base = np.dstack(
                    (ends_xy, np.full(ends_xy.shape[:2], plan.lower.height))
                )
                wall_panels(
                    meshes, base, base + [0, 0, HEADROOM_M], material="interior plaster"
                )
    landing = shapely.union_all(road_landings)
    parking_floor = plan.parking_floor.union(landing)
    raised = plan.gallery.footprint.union(parking_floor)
    driveway = not landing.is_empty
    paved = None
    if driveway:
        aisle = (
            circulation.pavement()
            if circulation is not None
            else route_area(plan.parking_axis, AISLE_WIDTH_M)
        )
        paved = landing.union(aisle.difference(plan.gallery.footprint))
    for part in polygons(raised):
        slab(
            meshes,
            "bridge structural concrete",
            part,
            plan.height,
            DECK_DEPTH_M,
            paved=paved,
            pedestrian=plan.gallery.footprint if driveway else part,
        )
        edge_guards(
            meshes,
            part,
            plan,
            (plan.host.boundary, plan.gallery.ports[0], *road_openings),
            all_edges=True,
        )
    for part in polygons(parking_floor):
        roof = plan.gallery.height + HEADROOM_M + DECK_DEPTH_M
        slab(
            meshes,
            "bridge structural concrete",
            part,
            lambda xy, z=roof: np.full(len(xy), z),
            DECK_DEPTH_M,
        )
    top = plan.gallery.height - DECK_DEPTH_M
    for pier, base in plan.piers:
        slab(
            meshes,
            "bridge deck",
            pier,
            lambda xy: np.full(len(xy), top),
            top - base + 0.20,
        )
    draw_tunnel_luminaires(meshes, plan.luminaires)
