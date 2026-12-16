"""Plan and verify approach repairs against assembled site surfaces."""

from dataclasses import replace
from functools import partial
from itertools import chain

import numpy as np
import shapely

from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.ground_deck_ramps import fit_ground_deck_ramp
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.road_deck_joints import ground_deck_joints
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.materials.roofs import ROOF_COVER
from outshine.terrain.ground_surface import (
    carriageway_material,
    indexed_surface_elevations,
    route_area,
)

from .road_deck_repairs import (
    HEADROOM_ALLOWANCE_M,
    _lower_surfaces,
    keeps_deck_headroom,
)
from .road_overpass_replacements import _surface


def _reservations(world, footprint):
    lower = tuple(_lower_surfaces(world, footprint))
    roofs = tuple(
        (mesh, domain, 0.5)
        for material in world
        if material.partition(" #")[0] in ROOF_COVER
        for mesh, domain in [_surface(world, material, footprint)]
        if not domain.is_empty
    )
    buildings = shapely.union_all(world.architecture.building_footprints).intersection(
        footprint
    )
    ground_exclusions = shapely.union_all(
        [
            buildings,
            *(area for name, _, area, _ in lower if name in ("rail ballast", "water")),
        ]
    )
    unknown = buildings.difference(
        shapely.union_all([area for _, area, _ in roofs]).buffer(PAVEMENT_SEAM_M)
    )
    crossings = tuple(
        area for name, _, area, _ in lower if name not in ("water", "rail ballast")
    )
    return (*[row[1:] for row in lower], *roofs), crossings, ground_exclusions, unknown


def ground_deck_repairs(source, world, decks, approaches, radius):
    graph = getattr(source, "transport_graph", None)
    if graph is None or not graph.bridge_joints or not decks:
        return (), decks
    extent = shapely.box(-radius, -radius, radius, radius)
    ports, _ = source.road_bridge_context
    joints = ground_deck_joints(
        graph,
        chain(source.features, source.viaduct_context),
        decks,
        source.metric,
        extent,
        ports,
    )
    if not joints:
        return (), decks
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    revisions = {}
    ramps = []
    occupied = shapely.Polygon()
    for joint in joints:
        original = joint.receiver.deck
        if any(
            network.outline_layer == original.outline_layer
            and network.outline == original.footprint
            for network in world.architecture.bridge_networks
        ):
            continue
        receiver = revisions.get(id(original), original)
        try:
            draft = fit_ground_deck_ramp(
                joint,
                receiver,
                ground,
                extent,
                decks,
                partial(_reservations, world),
            )
        except (ValueError, shapely.GEOSException):
            continue
        if draft is None:
            continue
        ramp = draft.ramp
        if any(
            approach.span is original
            and not ramp.receiver.footprint.covers(approach.deck_contact)
            for approach in approaches
        ):
            continue
        space = route_area(ramp.starter, carriageway_width(ramp.ground_tags)).union(
            ramp.connection.road.footprint
        )
        if occupied.intersection(space).area > CONTACT_TOLERANCE_M or any(
            contact.matches_deck(receiver) and not contact.matches_deck(ramp.receiver)
            for planned in ramps
            for contact in planned.ramp.connection.contacts
        ):
            continue
        revisions[id(original)] = ramp.receiver
        ramps.append(draft)
        occupied = occupied.union(space)
    return tuple(ramps), tuple(revisions.get(id(deck), deck) for deck in decks)


def rejoin_ground_deck_ramps(drafts, world):
    joined = []
    for draft in drafts:
        ramp = draft.ramp
        mesh = world.ground_pavement(carriageway_material(ramp.ground_tags))
        floors, _, _, occupied = _reservations(world, _below_ramp(ramp.connection.road))
        connection = draft.fit(
            indexed_surface_elevations(mesh),
            ground_pavement=Mesh(*mesh),
            lower=tuple(
                (floor, area, gap + HEADROOM_ALLOWANCE_M) for floor, area, gap in floors
            ),
            occupied=occupied,
        )
        if connection is None:
            return ()
        joined.append(replace(ramp, connection=connection))
    return tuple(joined)


def _profile(axis):
    stations = np.linspace(
        0.001, axis.length - 0.001, 1 + int(np.ceil(axis.length / 0.1))
    )
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    return stations, xy


def _joint_step(road, edge, centre, width, pavement):
    axis = np.asarray(road.axes[0].coords)
    neighbour = axis[1] if np.array_equal(centre, axis[0]) else axis[-2]
    outward = np.asarray(centre) - neighbour
    outward /= np.linalg.norm(outward)
    across = outward[::-1] * [-1, 1]
    lanes = centre + np.outer(np.linspace(-0.45, 0.45, 25) * width, across)
    rays = shapely.linestrings(lanes[:, None, :] + np.outer([-width, width], outward))
    contacts = shapely.intersection(rays, edge)
    if np.any(
        shapely.is_empty(contacts)
        | (shapely.get_type_id(contacts) != shapely.GeometryType.POINT)
    ):
        return np.inf
    xy = shapely.get_coordinates(contacts)
    offset = 0.001 * outward
    approach = road.height(xy - offset)
    attached = pavement(xy + offset, ceiling=approach + PAVEMENT_SEAM_M)
    return np.max(abs(approach - attached))


def _below_ramp(road):
    return road.footprint.difference(road.ground_anchors[0].buffer(CONTACT_TOLERANCE_M))


def _clearance(world, road, width):
    slab = Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles)
    lower, _, _, unknown = _reservations(world, _below_ramp(road))
    if unknown.area > CONTACT_TOLERANCE_M:
        return False
    for floor, domain, gap in lower:
        points, a, b = surface_overlay(slab, floor, domain)
        if np.any(
            face_height(slab, a, points) - face_height(floor, b, points)
            < gap - CONTACT_TOLERANCE_M
        ):
            return False
    swept = route_area(road.axes[0], width).intersection(road.footprint)
    return keeps_deck_headroom(world, road, swept)


def accepts_ground_deck_ramp(ramp, before, after):
    road = ramp.connection.road
    if "road" not in after or not any(
        road is item for item in after.architecture.bridge_networks
    ):
        return False
    pavement = indexed_surface_elevations(after["road"])
    material = carriageway_material(ramp.ground_tags)
    native = indexed_surface_elevations(after.ground_pavement(material))
    axis = road.axes[0]
    maximum_grade = GRADE_LIMITS[ramp.ground_tags["class"]]
    stations, xy = _profile(axis)
    target = road.height(xy)
    z = pavement(xy, ceiling=target + PAVEMENT_SEAM_M)
    if not np.allclose(z, target, atol=PAVEMENT_SEAM_M, rtol=0) or np.any(
        abs(np.diff(z) / np.diff(stations)) > maximum_grade
    ):
        return False
    stations, xy = _profile(ramp.starter)
    z = native(xy)
    if not np.isfinite(z).all() or np.any(
        abs(np.diff(z) / np.diff(stations)) > maximum_grade
    ):
        return False
    width = carriageway_width(ramp.ground_tags)
    steps = (
        _joint_step(road, edge, centre, width, surface)
        for edge, centre, surface in zip(
            road.pavement_contacts,
            (axis.coords[0], axis.coords[-1]),
            (native, pavement),
            strict=True,
        )
    )
    if any(not step <= PAVEMENT_SEAM_M for step in steps) or not _clearance(
        after, road, width
    ):
        return False
    domain = _below_ramp(road)
    retained = {name: area for name, _, area, _ in _lower_surfaces(after, domain)}
    return all(
        name in retained
        and area.difference(retained[name].buffer(PAVEMENT_SEAM_M)).area
        <= CONTACT_TOLERANCE_M
        for name, _, area, _ in _lower_surfaces(before, domain)
    )
