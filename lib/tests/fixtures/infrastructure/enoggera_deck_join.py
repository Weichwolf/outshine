"""Replay a replacement for the discontinuous upper Enoggera motorway join."""

from itertools import chain, product
from math import ceil

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approaches import DESIGN_TIE_IN_M
from outshine.architecture.transport.bridges import (
    GUARD_INSET_M,
    GUARD_POST_HALF_WIDTH_M,
)
from outshine.architecture.transport.road_bridge_networks import RoadBridgeNetwork
from outshine.architecture.transport.road_connection import cubic_road_connection
from outshine.architecture.transport.road_deck_connection import (
    FittedRoadConnection,
    RoadDeckContact,
    cut_road_deck_terminal,
)
from outshine.architecture.transport.road_deck_joints import road_deck_joints
from outshine.architecture.transport.road_deck_profiles import minimum_deck_lift
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import (
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.world.road_overpass_replacements import PAVEMENT_SEAM_M
from scipy.interpolate import CubicHermiteSpline

from .enoggera_road_review import _surface_reservations


def _port(axis, station):
    xy = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [station - 0.1, station, station + 0.1])
    )
    tangent = xy[2] - xy[0]
    return xy[1], tangent / np.linalg.norm(tangent)


def _terminal(deck, road, station, toward, protected, pavement_width):
    centre, tangent = _port(road, station)
    retiring = road.interpolate(station + 4 * toward)
    terminal = cut_road_deck_terminal(deck, centre, tangent, retiring, protected)
    if terminal is None:
        raise ValueError("The selected deck cut would lose a retained connection")
    edge = terminal.edge
    position = edge.project(shapely.Point(centre))
    half_width = (
        pavement_width / 2 + GUARD_INSET_M + GUARD_POST_HALF_WIDTH_M + PAVEMENT_SEAM_M
    )
    seats = []
    for segment in shapely.get_parts(edge.intersection(deck.pavement)):
        if segment.geom_type != "LineString" or segment.length < 2 * half_width:
            continue
        start, end = sorted(
            edge.project(shapely.Point(xy))
            for xy in (segment.coords[0], segment.coords[-1])
        )
        seats.append(float(np.clip(position, start + half_width, end - half_width)))
    if not seats:
        raise ValueError(
            "The selected deck cut cannot seat the required pavement width"
        )
    inset = min(seats, key=lambda offset: abs(offset - position))
    return terminal, (shapely.get_coordinates(edge.interpolate(inset))[0], tangent)


def _ribbon(axis, terminals, ports, lower, occupied):
    points = shapely.get_coordinates(shapely.segmentize(axis, 0.45))
    (start, v0), (end, v1) = ports
    directions = np.vstack((v0, points[2:] - points[:-2], v1))
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    normals = directions[:, ::-1] * [-1, 1]
    stations = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    fraction = stations / stations[-1]
    edges = [np.asarray(terminal.edge.coords)[[0, -1]] for terminal in terminals]
    widths = np.sort(
        [(edges[0] - start) @ normals[0], (edges[1] - end) @ normals[-1]], axis=1
    )
    sides = widths[0] + fraction[:, None] * (widths[1] - widths[0])
    offsets = np.column_stack((sides[:, 0], np.zeros(len(points)), sides[:, 1]))
    xy = points[:, None, :] + offsets[:, :, None] * normals[:, None, :]
    departure, arrival = (terminal.deck for terminal in terminals)
    gradients = np.array(
        [departure.surface_gradient(start), arrival.surface_gradient(end)]
    )
    profile = CubicHermiteSpline(
        [0, stations[-1]],
        [departure.height(start), arrival.height(end)],
        np.einsum("ij,ij->i", gradients, directions[[0, -1]]),
    )
    crossfall = np.einsum("ij,ij->i", gradients, normals[[0, -1]])
    crown = profile(stations)
    height = crown[:, None] + offsets * (
        crossfall[0] + fraction[:, None] * (crossfall[1] - crossfall[0])
    )
    height[0], height[-1] = departure.height(xy[0]), arrival.height(xy[-1])
    grade = np.diff(height, axis=0) / np.linalg.norm(np.diff(xy, axis=0), axis=2)
    if np.max(abs(grade)) > GRADE_LIMITS["motorway"]:
        raise ValueError("The sampled motorway tracks exceed the grade limit")
    area = shapely.Polygon([*xy[:, 0], *xy[::-1, -1]])
    if (
        not area.is_valid
        or area.intersection(occupied).area > 1e-6
        or any(area.intersection(t.deck.footprint).area > 1e-6 for t in terminals)
    ):
        raise ValueError("The replacement ribbon overlaps retained construction")
    vertices = np.dstack((xy, height)).reshape(-1, 3)
    nodes = np.arange(len(vertices)).reshape(-1, 3)
    a, b = nodes[:-1, :-1], nodes[:-1, 1:]
    c, d = nodes[1:, :-1], nodes[1:, 1:]
    triangles = np.stack((a, c, b, b, c, d), axis=-1).reshape(-1, 3)
    shape = 16 * fraction**2 * (1 - fraction) ** 2
    lift = minimum_deck_lift(
        Mesh(vertices, triangles), np.repeat(shape, 3), area, lower, SLAB_DEPTH
    )
    if lift is None:
        raise ValueError("The required headroom conflicts with a fixed deck contact")
    height += lift * shape[:, None]
    grade = np.diff(height, axis=0) / np.linalg.norm(np.diff(xy, axis=0), axis=2)
    if np.max(abs(grade)) > GRADE_LIMITS["motorway"]:
        raise ValueError("The raised motorway tracks exceed the grade limit")
    return area, Mesh(np.dstack((xy, height)).reshape(-1, 3), triangles), lift


def _seat_candidates(approach, flow, width):
    stride = ceil(width)
    for setback in range(stride, int(2 * DESIGN_TIE_IN_M) + 1, stride):
        station = approach.axis.length - setback if flow > 0 else setback
        if not 4 < station < approach.axis.length - 4:
            continue
        try:
            seat = _terminal(
                approach.deck, approach.axis, station, flow, approach.protected, width
            )
        except ValueError:
            continue
        yield setback, seat


def _find_ribbon(approaches, width, lower, occupied):
    candidates = product(
        _seat_candidates(approaches[0], 1, width),
        _seat_candidates(approaches[1], -1, width),
    )
    for tested, ((before, a), (after, b)) in enumerate(
        sorted(candidates, key=lambda pair: (pair[0][0] + pair[1][0], pair[0][0])), 1
    ):
        terminals, ports = zip(a, b, strict=True)
        axis = cubic_road_connection(
            *ports, handles=(1 / 3, 1 / 3), minimum_radius_m=22.5, error_m=0.025
        )
        if axis is None:
            continue
        try:
            footprint, top, lift = _ribbon(axis, terminals, ports, lower, occupied)
        except ValueError:
            continue
        return (
            terminals,
            axis,
            footprint,
            top,
            {"setbacks_m": [before, after], "lift_m": lift, "tested_pairs": tested},
        )
    raise ValueError("No deck transition fits the bounded setback search")


def enoggera_deck_join(source, decks, design, radius, floor, replaced):
    joints = road_deck_joints(
        source.transport_graph,
        chain(source.features, source.viaduct_context),
        decks,
        source.metric,
        shapely.box(-radius, -radius, radius, radius),
    )
    if len(joints) != 1:
        raise ValueError(
            f"Expected one unambiguous deck joint in the review, found {len(joints)}"
        )
    joint = joints[0]
    approaches = joint.departure, joint.arrival
    evidence = [
        [approach.deck.outline_id, approach.source_way] for approach in approaches
    ]
    if evidence != design["expected_evidence"]:
        raise ValueError(f"The directed deck joint changed: {evidence}")
    occupied = shapely.union_all(
        [
            deck.footprint
            for deck in decks
            if deck is not approaches[0].deck
            and deck is not approaches[1].deck
            and deck.footprint != replaced
        ]
    )
    terminals, axis, footprint, top, search = _find_ribbon(
        approaches,
        design["pavement_width_m"],
        ((floor, DEFAULT_ROAD_CLEARANCE_M + design["headroom_allowance_m"]),),
        occupied,
    )
    seats = tuple(
        RoadDeckContact(
            terminal.deck.outline_id,
            polygonal_area(
                terminal.deck.pavement.intersection(terminal.edge.buffer(0.05))
            ),
            terminal.edge,
        )
        for terminal in terminals
    )
    reservations = shapely.union_all(
        [
            route_area(line, width).buffer(1)
            for line, tags in source.road_bridge_context[1]
            if (width := at_grade_width(tags)) and line.dwithin(footprint, 20)
        ]
    )
    revised_decks = {terminal.deck.outline_id: terminal.deck for terminal in terminals}
    connection = RoadBridgeNetwork(
        footprint,
        footprint,
        reservations,
        terminals[-1].deck.outline_layer,
        frozenset({id(axis)}),
        None,
        top,
        close_surface(top, SLAB_DEPTH),
        tuple(seat.edge for seat in seats),
        (axis,),
        edge_markings=True,
    )
    return (
        tuple(revised_decks.get(deck.outline_id, deck) for deck in decks),
        FittedRoadConnection(connection, seats),
        search,
    )


def measure_deck_join(world, connection, required_width):
    road = connection.road
    (axis,) = road.axes
    pavement = indexed_surface_elevations(world["road"])
    structure = indexed_surface_elevations(world["bridge deck"])
    stations = np.linspace(
        0.001, axis.length - 0.001, 1 + int(np.ceil(axis.length / 0.1))
    )
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    design = road.height(xy)
    height = pavement(xy, ceiling=design + PAVEMENT_SEAM_M)
    if not np.allclose(height, design, atol=PAVEMENT_SEAM_M, rtol=0):
        raise ValueError("The emitted deck does not carry the motorway course")
    grade = np.max(abs(np.diff(height) / np.diff(stations)))
    if grade > GRADE_LIMITS["motorway"]:
        raise ValueError("The emitted deck exceeds the motorway grade")

    maximum_step = 0.0
    for edge, centre in zip(
        road.anchors, (axis.coords[0], axis.coords[-1]), strict=True
    ):
        station = shapely.line_locate_point(edge, shapely.Point(centre))
        lane = station + np.linspace(-required_width / 2, required_width / 2, 65)
        if lane[0] < 0 or lane[-1] > edge.length:
            raise ValueError("The abutment cannot fit the required pavement width")
        offsets = np.linspace(0.03, 0.97, 65) * edge.length
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(edge, np.r_[lane, offsets])
        )
        dx, dy = np.asarray(edge.coords)[-1] - edge.coords[0]
        step = 0.001 * np.array([-dy, dx]) / np.hypot(dx, dy)
        if shapely.contains_xy(road.footprint, *(np.asarray(centre) + step)):
            step = -step
        before = road.height(xy - step)
        after = pavement(xy + step, ceiling=before + PAVEMENT_SEAM_M)
        deck = structure(xy[65:] + step, ceiling=before[65:] + PAVEMENT_SEAM_M)
        after[65:] = np.maximum(after[65:], deck)
        if not np.allclose(before, after, atol=PAVEMENT_SEAM_M, rtol=0):
            raise ValueError("A deck seam loses usable pavement or structural contact")
        maximum_step = max(maximum_step, float(np.max(abs(before - after))))

    slab = Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles)
    lower = Mesh(*world.ground_pavement("road"))
    xy, a, b = surface_overlay(slab, lower, road.footprint)
    clearance = face_height(slab, a, xy) - face_height(lower, b, xy)
    if (
        not len(clearance)
        or clearance.min() < DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M
    ):
        raise ValueError("The emitted ramp does not clear the lower ground roads")
    swept = route_area(axis, required_width)
    for obstacle, domain, gap in _surface_reservations(
        world, ("bridge deck", "bridge metal"), swept, DEFAULT_ROAD_CLEARANCE_M
    ):
        xy, a, b = surface_overlay(road.top, obstacle, domain)
        if not len(a):
            continue
        separation = face_height(obstacle, b, xy) - face_height(road.top, a, xy)
        pairs, owners = np.unique(np.c_[a, b], axis=0, return_inverse=True)
        low = np.full(len(pairs), np.inf)
        high = np.full(len(pairs), -np.inf)
        np.minimum.at(low, owners, separation)
        np.maximum.at(high, owners, separation)
        if np.any((high > PAVEMENT_SEAM_M) & (low < gap)):
            raise ValueError(
                "A bridge surface intrudes into the new ramp's usable width"
            )
    return {
        "length_m": axis.length,
        "pavement_probes": len(stations),
        "maximum_grade": float(grade),
        "maximum_seam_step_m": maximum_step,
        "minimum_road_clearance_m": float(clearance.min()),
    }
