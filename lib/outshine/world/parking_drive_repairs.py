"""Fit a vehicle approach to the same supported parking floor as a pedestrian stair."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import islice

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.buildings.parking_stair_access import HEADROOM_M
from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.parking_bays import (
    BAY_PAINT_OFFSET_M,
    ParkingBay,
    fit_parking_bays,
    parking_bay_luminaires,
)
from outshine.architecture.transport.parking_circulation import (
    ParkingCirculation,
    fit_parking_circulation,
)
from outshine.architecture.transport.parking_decks import EXIT_ALIGNMENT_M
from outshine.architecture.transport.pavement_paint import draw_projected_paint
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    fit_road_deck_connection,
)
from outshine.architecture.transport.road_grades import carriageway_width
from outshine.architecture.transport.route_class import route_directions
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.service_maneuver import vehicle_sweep
from outshine.architecture.transport.tunnel_lighting import draw_tunnel_luminaires
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, face_height
from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.terrain.lattice import terrain_grid

from .road_connection_repairs import (
    RoadConnectionRepair,
    _clearance_floors,
    _retained_floors,
    accepts_road_connection,
)

VEHICLE_CLEARANCE_M = 2.30
PAINT_MARGIN_M = 0.025
CURVE_RADII_M = (5.5, 4.5, 4.0)
APPROACH_SETBACKS = (0.6, 1.0, 1.4)


@dataclass(frozen=True, slots=True)
class ParkingDriveRepair:
    repair: RoadConnectionRepair
    parking_axis: shapely.LineString
    landing: shapely.Polygon
    opening: shapely.Geometry
    elevation: float
    circulation: ParkingCirculation | None = None
    bays: tuple[ParkingBay, ...] = ()

    @property
    def connection(self):
        return self.repair.connection

    def clearance(self):
        top = self.connection.road.top
        floor = top.vertices[top.triangles] - [0, 0, 0.10]
        return ClearanceCut(floor, VEHICLE_CLEARANCE_M + 0.10)

    def serves(self, access):
        return (
            self.parking_axis.equals(access.parking_axis)
            and abs(self.elevation - access.gallery.height) <= PAVEMENT_SEAM_M
            and access.host.buffer(CONTACT_TOLERANCE_M).covers(self.landing)
            and access.parking_floor.intersection(self.landing).area
            > CONTACT_TOLERANCE_M**2
        )


@dataclass(frozen=True, slots=True)
class ParkingReceiver:
    footprint: shapely.Polygon
    outline_id: int
    elevation: float
    outline_layer: int

    @property
    def pavement(self):
        return self.footprint

    def height(self, points):
        return np.full(len(points), self.elevation)

    def soffit(self, points):
        return self.height(points) - SLAB_DEPTH


def _key(point):
    return tuple(np.round(point, 6))


def _access_links(features, extent):
    ports, bridges = defaultdict(list), []
    for name, shape, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "service"
            or tags.get("id") is None
            or any(
                tags.get(mode) in NON_PUBLIC
                for mode in ("access", "motor_vehicle", "motorcar")
            )
            or route_directions(tags) != (1, -1)
            or not shape.geom_type.endswith("LineString")
        ):
            continue
        on_ground = at_grade_width(tags) is not None
        bridge = (
            tags.get("brunnel") == "bridge" and tags.get("service") != "parking_aisle"
        )
        if not (on_ground or bridge):
            continue
        for axis in shapely.get_parts(shape):
            if not extent.covers(axis) or not axis.is_simple or axis.is_ring:
                continue
            if bridge:
                bridges.append((axis, tags, shape))
            else:
                ports[_key(axis.coords[-1])].append((axis, tags))
                ports[_key(axis.coords[0])].append((axis.reverse(), tags))
    return ports, bridges


def _drive_candidates(access, ports, bridges):
    if not access.motor_directions:
        return
    aisle = access.parking_axis
    for axis, tags, source_shape in bridges:
        for ramp in (axis, axis.reverse()):
            start = _key(ramp.coords[0])
            end = shapely.Point(ramp.coords[-1])
            if len(ports[start]) != 1 or not aisle.dwithin(end, EXIT_ALIGNMENT_M):
                continue
            ground, ground_tags = ports[start][0]
            target = aisle.interpolate(aisle.project(end))
            yield ramp, tags, source_shape, ground, ground_tags, target


def _courses(ramp, ground, target, width):
    for multiple in APPROACH_SETBACKS:
        reach = multiple * width
        if ground.length <= reach:
            continue
        tail = substring(ground, ground.length - reach, ground.length)
        raw = np.vstack((np.asarray(tail.coords)[:-1], np.asarray(ramp.coords)))
        delta = raw[-1] - raw[-2]
        raw[-1] = np.asarray(target.coords)[0] + delta / np.linalg.norm(delta) * (
            width / 3
        )
        for radius in CURVE_RADII_M:
            try:
                points, _ = plan_horizontal_axis(
                    raw,
                    {
                        "model": "circle",
                        "radius_m": radius,
                        "error_m": 0.018,
                        "end_guard_m": 0.6,
                        "maximum_shift_m": width / 2,
                    },
                )
            except ValueError:
                continue
            yield shapely.LineString(points), tail, radius


def _branches(ramp, source_shape, access, bridges):
    for branch, _, shape in bridges:
        if shape is not source_shape or branch.equals(ramp):
            continue
        a, b = map(shapely.Point, (branch.coords[0], branch.coords[-1]))
        if any(
            ramp.dwithin(joint, EXIT_ALIGNMENT_M)
            and access.parking_axis.dwithin(port, EXIT_ALIGNMENT_M)
            for joint, port in ((a, b), (b, a))
        ):
            yield branch


def _fit_drive(source, world, access, candidate, bridges, terrain, pavement, extent):
    ramp, tags, source_shape, ground, ground_tags, target = candidate
    width = min(carriageway_width(tags), carriageway_width(ground_tags))
    tags = tags | {"width": width}
    layer = tags.get("layer", 1)
    receiver = ParkingReceiver(
        access.parking_floor, tags["id"], access.gallery.height, layer
    )
    walls = shapely.union_all(
        [
            area
            for area in world.architecture.building_footprints
            if not area.equals(access.host)
        ]
    )
    existing = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    for axis, tail, radius in islice(_courses(ramp, ground, target, width), 6):
        ribbon = route_area(axis, width)
        if (
            not extent.covers(ribbon)
            or ribbon.intersection(access.gallery.footprint).area
            > CONTACT_TOLERANCE_M**2
        ):
            continue
        cut = route_area(tail, 2 * width).buffer(PAVEMENT_SEAM_M).intersection(ribbon)
        floors = tuple(
            _retained_floors(world, ribbon.difference(access.parking_floor), cut)
        )
        fit = fit_road_deck_connection(
            axis,
            tags,
            receiver,
            terrain,
            existing,
            cut_length_m=tail.length + 3 * width,
            cut_depth_m=SLAB_DEPTH,
            occupied=walls,
            ground_pavement=pavement,
            lower=tuple(_clearance_floors(source, floors, ribbon)),
            direct_profile=True,
        )
        if fit is None:
            continue
        (seat,) = fit.contacts
        if not access.host.buffer(CONTACT_TOLERANCE_M).covers(seat.pavement):
            continue
        deck = access.parking_floor.union(seat.pavement)
        support = shapely.union_all(
            [
                fit.road.footprint,
                deck,
                world.support.road_footprint,
            ]
        )
        if not shapely.covers(
            support.buffer(CONTACT_TOLERANCE_M), vehicle_sweep(axis, (1, -1), radius)
        ).all():
            continue
        roof_clearance = fit.road.footprint.intersection(access.host)
        if (
            roof_clearance.intersection(access.stair.footprint).area
            > CONTACT_TOLERANCE_M**2
        ):
            continue
        replacements = (ramp, *_branches(ramp, source_shape, access, bridges))
        road = replace(
            fit.road,
            ground_replacements=(GroundRouteReplacement(ground_tags["id"], tail),),
        )
        connection = replace(
            fit,
            road=road,
            contacts=(),
            span_seams=(seat.edge,),
            replaced_source_sections=tuple(
                (tags["id"], layer, axis) for axis in replacements
            ),
        )
        repair = RoadConnectionRepair(connection, cut, floors)
        drive = ParkingDriveRepair(
            repair, access.parking_axis, seat.pavement, seat.edge, access.gallery.height
        )
        circulation = fit_parking_circulation(
            access.parking_axis,
            road.axes[0],
            deck,
            road.footprint,
            access.motor_directions,
        )
        if circulation is not None:
            yield replace(drive, circulation=circulation)
        yield drive


def parking_drive_repairs(source, world, radius):
    if not world.architecture.parking_stair_access:
        return
    extent = shapely.box(-radius, -radius, radius, radius)
    ports, bridges = _access_links(source.features, extent)
    if not ports or not bridges:
        return
    terrain = getattr(source, "road_terrain", None)
    grid = terrain.grid(radius) if terrain is not None else None
    ground = BridgeGround(source, *(grid or terrain_grid(source, radius)))
    pavement = Mesh(*world.ground_pavement("road"))
    for access in world.architecture.parking_stair_access:
        for candidate in _drive_candidates(access, ports, bridges):
            yield from _fit_drive(
                source, world, access, candidate, bridges, ground, pavement, extent
            )


def _parking_floor(world, area, elevation):
    panels = []
    for material in ("road", "paving", "bridge structural concrete"):
        if material in world:
            vertices, faces = (np.asarray(part) for part in world[material])
            if not len(faces):
                continue
            level = np.all(
                abs(vertices[faces, 2] - elevation) <= PAVEMENT_SEAM_M, axis=1
            )
            panels.extend(shapely.polygons(vertices[faces[level], :2]))
    return polygonal_area(shapely.union_all(shapely.intersection(panels, area)))


def _keeps_circulation(world, drive):
    road = drive.connection.road
    area = drive.circulation.swept
    deck = area.difference(road.footprint)
    support = _parking_floor(world, deck, drive.elevation)
    if (
        deck.difference(support.buffer(CONTACT_TOLERANCE_M)).area
        > CONTACT_TOLERANCE_M**2
    ):
        return False
    floors = []
    for part in polygons(deck):
        vertices, faces = cap_mesh(part, lambda xy: np.full(len(xy), drive.elevation))
        floors.append(vertices[faces])
    top = road.top
    cells = shapely.polygons(top.vertices[top.triangles, :2])
    for index in shapely.STRtree(cells).query(area, "intersects"):
        for part in polygons(cells[index].intersection(area)):
            if part.area <= 1e-9:
                continue
            vertices, faces = cap_mesh(
                part,
                lambda xy, index=index: face_height(top, np.full(len(xy), index), xy),
            )
            floors.append(vertices[faces])
    triangles = np.concatenate(floors)
    edges = triangles[:, 1:, :2] - triangles[:, :1, :2]
    stable = (
        abs(edges[:, 0, 0] * edges[:, 1, 1] - edges[:, 0, 1] * edges[:, 1, 0]) > 2e-10
    )
    sweep = ClearanceCut(
        triangles[stable] + [0, 0, PAINT_MARGIN_M],
        VEHICLE_CLEARANCE_M - PAINT_MARGIN_M - CONTACT_TOLERANCE_M,
    )
    return not any(sweep.intersects_surface(*world[material]) for material in world)


def accepts_parking_drive(world, drive):
    receivers = [
        access
        for access in world.architecture.parking_stair_access
        if drive.serves(access)
    ]
    return (
        len(receivers) == 1
        and accepts_road_connection(world, drive.repair)
        and (drive.circulation is None or _keeps_circulation(world, drive))
    )


def _parking_obstacles(world, bounds, bottom, top):
    lower, upper = np.asarray(bounds).reshape(2, 2)
    for vertices, faces in world.values():
        if not len(faces):
            continue
        triangles = np.asarray(vertices)[np.asarray(faces)]
        minima, maxima = triangles.min(axis=1), triangles.max(axis=1)
        overlaps = (
            (maxima[:, 2] > bottom)
            & (minima[:, 2] < top)
            & (minima[:, :2] <= upper).all(axis=1)
            & (maxima[:, :2] >= lower).all(axis=1)
        )
        selected = triangles[overlaps].reshape(-1, 3)
        if len(selected):
            yield selected, np.arange(len(selected)).reshape(-1, 3)


def mount_parking_bays(world, drive):
    if drive.circulation is None:
        return
    access = next(
        plan for plan in world.architecture.parking_stair_access if drive.serves(plan)
    )
    deck = access.parking_floor.union(drive.landing)
    elevations = lambda xy: np.full(len(xy), drive.elevation)
    candidates = fit_parking_bays(drive.circulation, deck, access.gallery.footprint)
    if not candidates:
        return
    support = _parking_floor(world, deck, drive.elevation)
    supported = support.buffer(CONTACT_TOLERANCE_M)
    clearance = VEHICLE_CLEARANCE_M - PAINT_MARGIN_M - CONTACT_TOLERANCE_M
    bottom = drive.elevation + PAINT_MARGIN_M
    obstacles = tuple(
        _parking_obstacles(world, deck.bounds, bottom, bottom + clearance)
    )
    accepted = []
    markings = []
    for bay in candidates:
        marking = bay.marking()
        if not (
            supported.covers(bay.maneuver.union(bay.footprint))
            and supported.covers(marking)
        ):
            continue
        vertices, faces = cap_mesh(bay.maneuver, elevations)
        cut = ClearanceCut(vertices[faces] + [0, 0, PAINT_MARGIN_M], clearance)
        if not any(cut.intersects_surface(*surface) for surface in obstacles):
            accepted.append(bay)
            markings.append(marking)
    if not accepted:
        return
    stripe = shapely.union_all(markings)
    draw_projected_paint(
        world.geometry,
        shapely.get_parts(stripe),
        *cap_mesh(support, elevations),
        offset_m=BAY_PAINT_OFFSET_M,
    )
    lights = parking_bay_luminaires(accepted, lambda xy: elevations(xy) + HEADROOM_M)
    draw_tunnel_luminaires(world.geometry, lights)
    world.architecture.parking_stair_access = tuple(
        replace(plan, luminaires=(*plan.luminaires, *lights))
        if plan is access
        else plan
        for plan in world.architecture.parking_stair_access
    )
    world.architecture.parking_drives = tuple(
        replace(drive, bays=tuple(accepted)) if item is drive else item
        for item in world.architecture.parking_drives
    )
