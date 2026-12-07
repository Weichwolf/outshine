"""Bind directed bridge joints to the pavement that carries each approach."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    MARKED_GROUND_LANE_WIDTH_M,
    mapped_carriageway_width,
    mapped_lane_count,
)

from .bridge_approaches import DESIGN_TIE_IN_M, BridgeApproach
from .road_bridges import DECK_END_STEP_M
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions
from .route_tiles import geography
from .viaducts import Viaduct


@dataclass(frozen=True, slots=True, eq=False)
class RoadDeckApproach:
    deck: Viaduct
    axis: shapely.LineString
    source_way: int
    protected: shapely.Geometry
    unsupported_m: float
    kind: str
    width: float


@dataclass(frozen=True, slots=True, eq=False)
class RoadDeckJoint:
    departure: RoadDeckApproach
    arrival: RoadDeckApproach
    source_point: tuple[int, int]
    step_m: float


@dataclass(frozen=True, slots=True, eq=False)
class GroundDeckJoint:
    ground: BridgeApproach
    axis: shapely.LineString
    tags: dict
    receiver: RoadDeckApproach
    toward_deck: bool


def _joint_ways(graph):
    nodes = {
        node for joint in graph.bridge_joints for node in (joint.lower, joint.upper)
    }
    arms = defaultdict(set)
    for path in graph.paths:
        if "motor" not in path.attributes.public_modes:
            continue
        (first, second), (last, previous) = path.nodes[:2], path.nodes[::-1][:2]
        for node, neighbor, flow in ((first, second, 1), (last, previous, -1)):
            if node not in nodes:
                continue
            for direction in path.attributes.directions:
                arms[node, direction == flow].add((path.source[1], neighbor.point))
    for joint in graph.bridge_joints:
        for allowed, departure, arrival in (
            (joint.to_lower, joint.upper, joint.lower),
            (joint.to_upper, joint.lower, joint.upper),
        ):
            if not allowed:
                continue
            ways = []
            for node, outgoing in ((departure, False), (arrival, True)):
                choices = {
                    way
                    for way, neighbor in arms[node, outgoing]
                    if node != joint.lower or neighbor == joint.lower_next
                }
                if len(choices) != 1:
                    break
                ways.append(choices.pop())
            if len(ways) == 2 and ways[0] != ways[1]:
                yield departure, arrival, *ways


def _seat(deck, axis, width, departure):
    from_joint = axis.reverse() if departure else axis
    search = substring(from_joint, 0, min(from_joint.length, 2 * DESIGN_TIE_IN_M))
    covered = search.intersection(deck.pavement)
    return min(
        (
            min(
                from_joint.project(shapely.Point(end))
                for end in (part.coords[0], part.coords[-1])
            )
            for part in shapely.get_parts(covered)
            if part.geom_type == "LineString" and part.length >= width / 2
        ),
        default=np.inf,
    )


def _approach(node, way, point, departure, carried, observed):
    options = {}
    for deck, shape, tags in carried[way, node.domain[1]]:
        (direction,) = route_directions(tags)
        axis = shape if direction > 0 else shape.reverse()
        end = axis.coords[-1] if departure else axis.coords[0]
        if np.linalg.norm(np.asarray(end) - point) > CONTACT_TOLERANCE_M:
            continue
        width = carriageway_width(tags)
        if width is None:
            continue
        onset = _seat(deck, axis, width, departure)
        if np.isfinite(onset):
            options[id(deck), axis.wkb] = (onset, deck, axis, tags)
    if not options:
        return None
    ranked = sorted(options.values(), key=lambda option: option[0])
    onset, deck, axis, tags = ranked[0]
    if len(ranked) > 1 and ranked[1][0] - onset <= CONTACT_TOLERANCE_M:
        return None
    protected = shapely.union_all(
        sorted(
            (
                shape
                for key in deck.carriageways
                if key in observed
                for shape, tags in (observed[key],)
                if tags.get("id") != way
            ),
            key=lambda shape: shape.wkb,
        )
    )
    kind = tags["class"]
    width = mapped_carriageway_width(tags)
    if width is None and kind in MARKED_GROUND_LANE_WIDTH_M:
        width = MARKED_GROUND_LANE_WIDTH_M[kind] * (mapped_lane_count(tags) or 1) + 0.75
    return RoadDeckApproach(
        deck, axis, way, protected, onset, kind, width or carriageway_width(tags)
    )


def _deck_roads(features, decks):
    observed = {
        id(shape): (shape, tags)
        for name, shape, tags in features
        if name == "transportation"
    }
    carried = defaultdict(list)
    for deck in decks:
        if not isinstance(deck, Viaduct) or deck.outline_id is None:
            continue
        for key in deck.carriageways:
            if key not in observed:
                continue
            shape, tags = observed[key]
            if (
                tags.get("id") is not None
                and tags.get("brunnel") == "bridge"
                and tags.get("layer") == deck.outline_layer
                and shape.geom_type == "LineString"
                and not shape.is_empty
                and len(route_directions(tags)) == 1
            ):
                carried[tags["id"], deck.outline_layer].append((deck, shape, tags))
    return observed, carried


def ground_deck_joints(graph, features, decks, project, extent, ground_ports):
    if not graph.bridge_joints or not ground_ports:
        return ()
    observed, carried = _deck_roads(features, decks)
    unsupported = defaultdict(list)
    for axis, tags in observed.values():
        key = tags.get("id"), tags.get("layer", 0)
        if (
            key not in carried
            and tags.get("brunnel") == "bridge"
            and tags.get("class") in GRADE_LIMITS
            and axis.geom_type == "LineString"
            and not axis.is_empty
            and len(route_directions(tags)) == 1
        ):
            unsupported[key].append((axis, tags))
    result = {}
    for departure, arrival, before, after in _joint_ways(graph):
        point = project(*geography(departure.point))[0]
        if not shapely.contains_xy(extent, *point):
            continue
        for free, seated, way, host, toward_deck in (
            (departure, arrival, before, after, True),
            (arrival, departure, after, before, False),
        ):
            approaches = {}
            for shape, tags in unsupported[way, free.domain[1]]:
                (direction,) = route_directions(tags)
                axis = shape if (direction > 0) == toward_deck else shape.reverse()
                if (
                    np.linalg.norm(np.asarray(axis.coords[-1]) - point)
                    > CONTACT_TOLERANCE_M
                ):
                    continue
                contact = ground_ports.get(
                    (free.domain[1], tuple(np.round(axis.coords[0], 6)))
                )
                if contact is not None and (
                    contact.entry if toward_deck else contact.exit
                ):
                    approaches[axis.wkb] = axis, tags, contact
            if len(approaches) != 1:
                continue
            receiver = _approach(
                seated, host, point, not toward_deck, carried, observed
            )
            if receiver is not None:
                axis, tags, contact = next(iter(approaches.values()))
                result[departure.point, before, after] = GroundDeckJoint(
                    contact, axis, tags, receiver, toward_deck
                )
    return tuple(result[key] for key in sorted(result))


def road_deck_joints(graph, features, decks, project, extent):
    """Find unseated one-to-one motor links with unambiguous local deck ownership."""
    if not graph.bridge_joints:
        return ()
    observed, carried = _deck_roads(features, decks)
    result = {}
    for departure, arrival, before, after in _joint_ways(graph):
        point = project(*geography(departure.point))[0]
        if not shapely.contains_xy(extent, *point):
            continue
        first = _approach(departure, before, point, True, carried, observed)
        last = _approach(arrival, after, point, False, carried, observed)
        if first is None or last is None or first.deck is last.deck:
            continue
        step = float(abs(first.deck.height(point) - last.deck.height(point)))
        if max(first.unsupported_m, last.unsupported_m, step) > DECK_END_STEP_M:
            result[departure.point, before, after] = RoadDeckJoint(
                first, last, departure.point, step
            )
    return tuple(
        result[key]
        for key in sorted(
            result,
            key=lambda key: (
                -max(
                    result[key].departure.unsupported_m,
                    result[key].arrival.unsupported_m,
                ),
                key,
            ),
        )
    )
