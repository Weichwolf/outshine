"""Keep incoming roads apart until their observed merge on a shared deck."""

from dataclasses import replace
from itertools import product

import numpy as np
import shapely

from outshine.architecture.transport.road_connection import (
    RAMP_RADIUS_M,
    divert_road_axis,
)
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.route_tiles import geography
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

MERGE_ALIGNMENT_TRIALS = 3


def _shares_observed_merge(exit, connection, graph, project):
    deck = exit.deck
    proposed = {way for way, _, _ in exit.course.sections}
    retained = {
        way
        for way, layer, _ in connection.replaced_source_sections
        if layer == deck.outline_layer and way not in proposed
    }
    if not retained:
        return False
    ends = set(exit.course.nodes)
    receiving = deck.footprint.buffer(CONTACT_TOLERANCE_M)
    for path in graph.bridge_road_paths:
        directions = path.attributes.directions
        if (
            path.source[1] not in retained
            or path.attributes.domain[1] != deck.outline_layer
            or "motor" not in path.attributes.public_modes
            or len(directions) != 1
        ):
            continue
        course = path.nodes[:: directions[0]]
        if course[-1] not in ends:
            continue
        original = shapely.LineString(
            project(*np.asarray([geography(node.point) for node in course]).T)
        )
        contact = original.intersection(exit.course.axis)
        if not contact.is_empty and receiving.covers(contact):
            return True
    return False


def _merge_obstructions(exit, mounted, graph, project):
    deck = exit.deck
    for connection in mounted:
        contacts = tuple(c for c in connection.contacts if c.matches_deck(deck))
        if not contacts or not _shares_observed_merge(exit, connection, graph, project):
            continue
        edges = shapely.union_all([contact.edge for contact in contacts])
        for axis in connection.road.axes:
            if axis.boundary.distance(edges) > PAVEMENT_SEAM_M:
                continue
            outside = exit.axis.intersection(axis).difference(deck.footprint)
            points = tuple(shapely.get_parts(outside))
            if len(points) >= 2 and all(isinstance(p, shapely.Point) for p in points):
                yield connection.road.footprint, points


def _separated_approaches(axis, width, obstructions):
    blocked = shapely.union_all([area for area, _ in obstructions])
    crossings = [axis.project(point) for _, points in obstructions for point in points]
    low, high = min(crossings), max(crossings)
    candidates = {}
    for before, after, fraction, multiple in product(
        (1.5, 2.0, 2.5, 3.0),
        (1.0, 1.5, 2.0),
        (0.25, 0.5, 0.75),
        (1.5, -1.5, 2.0, -2.0, 2.5, -2.5, 3.0, -3.0),
    ):
        curve = divert_road_axis(
            axis,
            low + fraction * (high - low),
            low - before * RAMP_RADIUS_M,
            min(high + after * RAMP_RADIUS_M, axis.length - width),
            multiple * width,
        )
        if (
            curve is not None
            and curve.is_simple
            and route_area(curve, width).intersection(blocked).area
            <= CONTACT_TOLERANCE_M**2
        ):
            candidates.setdefault(curve.wkb, (abs(multiple), curve))
    ordered = sorted(candidates.values(), key=lambda item: (item[0], item[1].length))
    return tuple(curve for _, curve in ordered[:MERGE_ALIGNMENT_TRIALS])


def separated_merge_exits(exits, width, mounted, graph, project):
    for index, exit in enumerate(exits):
        if exit.deck is None:
            continue
        obstructions = tuple(_merge_obstructions(exit, mounted, graph, project))
        if not obstructions:
            continue
        for axis in _separated_approaches(exit.axis, width, obstructions):
            yield (*exits[:index], replace(exit, axis=axis), *exits[index + 1 :])
