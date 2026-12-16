"""Fit a bounded motorway transition between two observed deck approaches."""

from dataclasses import dataclass
from itertools import product
from math import ceil

import numpy as np
import shapely
from scipy.interpolate import CubicHermiteSpline
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_approaches import DESIGN_TIE_IN_M
from .bridges import GUARD_INSET_M, GUARD_POST_HALF_WIDTH_M
from .deck_clearance import SLAB_DEPTH
from .road_bridge_networks import RoadBridgeNetwork
from .road_connection import cubic_road_connection
from .road_deck_connection import (
    PAVEMENT_SEAM_M,
    FittedRoadConnection,
    RoadDeckContact,
    RoadDeckTerminal,
    cut_road_deck_terminal,
)
from .road_deck_joints import RoadDeckJoint
from .road_deck_profiles import minimum_deck_adjustment, retained_deck_is_lower
from .road_grades import GRADE_LIMITS
from .surface import close_surface
from .viaducts import DEFAULT_ROAD_CLEARANCE_M


@dataclass(frozen=True, slots=True)
class RoadDeckTransition:
    joint: RoadDeckJoint
    terminals: tuple[RoadDeckTerminal, RoadDeckTerminal]
    connection: FittedRoadConnection
    width: float
    setbacks_m: tuple[int, int]
    vertical_adjustment_m: float
    tested_pairs: int

    def replace_decks(self, decks):
        originals = self.joint.departure.deck, self.joint.arrival.deck
        revisions = {
            id(old): terminal.deck
            for old, terminal in zip(originals, self.terminals, strict=True)
        }
        return tuple(revisions.get(id(deck), deck) for deck in decks)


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


def _stacked_clearances(surface, area, retained_decks, clearance):
    floors, ceilings = [], []
    for deck in retained_decks:
        overlap = area.intersection(deck.footprint)
        if overlap.area <= CONTACT_TOLERANCE_M**2:
            continue
        if retained_deck_is_lower(surface, deck.top, overlap):
            floors.append((deck.top, clearance))
        else:
            ceiling = Mesh(deck.top.vertices - [0, 0, SLAB_DEPTH], deck.top.triangles)
            ceilings.append((ceiling, clearance))
    return floors, ceilings


def _ribbon(
    axis, terminals, ports, lower, occupied, extent, retained_decks, road_clearance
):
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
        or not extent.covers(area)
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
    surface = Mesh(vertices, triangles)
    crossed, ceilings = _stacked_clearances(
        surface, area, retained_decks, road_clearance
    )
    adjustment = minimum_deck_adjustment(
        surface, np.repeat(shape, 3), area, (*lower, *crossed), ceilings, SLAB_DEPTH
    )
    if adjustment is None:
        raise ValueError("The required headroom conflicts with a fixed deck contact")
    height += adjustment * shape[:, None]
    grade = np.diff(height, axis=0) / np.linalg.norm(np.diff(xy, axis=0), axis=2)
    if np.max(abs(grade)) > GRADE_LIMITS["motorway"]:
        raise ValueError("The adjusted motorway tracks exceed the grade limit")
    return area, Mesh(np.dstack((xy, height)).reshape(-1, 3), triangles), adjustment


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


def _find_ribbon(
    approaches, width, lower, occupied, extent, retained_decks, road_clearance
):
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
            footprint, top, adjustment = _ribbon(
                axis,
                terminals,
                ports,
                lower,
                occupied,
                extent,
                retained_decks,
                road_clearance,
            )
        except ValueError:
            continue
        return (
            terminals,
            axis,
            footprint,
            top,
            (before, after),
            adjustment,
            tested,
        )
    return None


def plan_deck_transition(
    joint,
    width,
    extent,
    lower,
    occupied,
    pier_exclusions,
    *,
    retained_decks=(),
    road_clearance=DEFAULT_ROAD_CLEARANCE_M,
):
    result = _find_ribbon(
        (joint.departure, joint.arrival),
        width,
        lower,
        occupied,
        extent,
        retained_decks,
        road_clearance,
    )
    if result is None:
        return None
    terminals, axis, footprint, top, setbacks, adjustment, tested = result
    pier_exclusions = shapely.union_all(
        [pier_exclusions, *(deck.footprint for deck in retained_decks)]
    )
    departure, arrival = joint.departure, joint.arrival
    before, after = setbacks
    replaced = (
        (
            departure.source_way,
            departure.deck.outline_layer,
            substring(
                departure.axis, departure.axis.length - before, departure.axis.length
            ),
        ),
        (
            arrival.source_way,
            arrival.deck.outline_layer,
            substring(arrival.axis, 0, after),
        ),
    )
    seats = tuple(
        RoadDeckContact(
            terminal.deck.outline_id,
            terminal.deck.outline_layer,
            polygonal_area(
                terminal.deck.pavement.intersection(terminal.edge.buffer(0.05))
            ),
            terminal.edge,
        )
        for terminal in terminals
    )
    road = RoadBridgeNetwork(
        footprint,
        footprint,
        pier_exclusions,
        terminals[-1].deck.outline_layer,
        frozenset({id(axis)}),
        None,
        top,
        close_surface(top, SLAB_DEPTH),
        (),
        (axis,),
        edge_markings=True,
        deck_seams=tuple(seat.edge for seat in seats),
    )
    return RoadDeckTransition(
        joint,
        terminals,
        FittedRoadConnection(road, seats, replaced),
        width,
        setbacks,
        adjustment,
        tested,
    )
