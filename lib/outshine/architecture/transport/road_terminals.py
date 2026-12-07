"""Associate paved deck terminals with their observed ground routes."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import chain, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_approaches import BridgeApproach
from .road_forks import ForkCourse, _at_grade, _course, _motorway_edges, _trace
from .road_grades import carriageway_width
from .route_class import route_directions
from .route_tiles import geography
from .viaducts import Viaduct


@dataclass(frozen=True, slots=True)
class RoadTerminalRun:
    deck: Viaduct
    tags: dict
    width: float
    seat: shapely.LineString
    approach: BridgeApproach
    shared: bool
    toward_deck: bool


@dataclass(frozen=True, slots=True)
class RoadTerminalJunction:
    main: RoadTerminalRun
    branch: RoadTerminalRun
    trunk: ForkCourse


def mapped_road_terminals(source, decks, extent):
    carried = {
        id(axis): (axis, tags)
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation"
        and axis.geom_type == "LineString"
        and tags.get("class") == "motorway"
        and tags.get("id")
        and tags.get("brunnel") == "bridge"
        and len(route_directions(tags)) == 1
    }
    if len(carried) < 2:
        return
    portals, _ = source.road_bridge_context
    seen = set()
    for deck in decks:
        if (
            not isinstance(deck, Viaduct)
            or deck.outline_id is None
            or deck.stack_spacing is not None
            or deck.shore_approaches
        ):
            continue
        roads = sorted(
            (carried[owner] for owner in deck.carriageways & carried.keys()),
            key=lambda row: (row[1]["id"], row[0].wkb),
        )
        shared = len({tags["id"] for _, tags in roads}) > 1
        for axis, tags in roads:
            width = carriageway_width(tags)
            if width is None or tags.get("layer") != deck.outline_layer:
                continue
            direction = route_directions(tags)[0]
            for inward, inside in ((1, axis), (-1, axis.reverse())):
                mouth = inside.coords[0]
                approach = portals.get((deck.outline_layer, tuple(np.round(mouth, 6))))
                if (
                    approach is None
                    or approach.road is None
                    or not (approach.entry if inward == direction else approach.exit)
                    or abs(approach.road.width - width) > CONTACT_TOLERANCE_M
                    or not extent.covers(shapely.Point(mouth))
                ):
                    continue
                seats = [
                    (
                        min(inside.project(shapely.Point(xy)) for xy in part.coords),
                        part.length,
                    )
                    for part in shapely.get_parts(inside.intersection(deck.pavement))
                    if part.geom_type == "LineString" and part.length >= 2 * width
                ]
                if not seats:
                    continue
                entry, run = min(seats)
                key = deck.outline_id, deck.outline_layer, tags["id"], mouth
                if entry <= width and key not in seen:
                    seen.add(key)
                    yield RoadTerminalRun(
                        deck,
                        tags,
                        width,
                        substring(inside, 0, entry + min(run / 2, 2 * width)),
                        approach,
                        shared,
                        inward == direction,
                    )


def mapped_terminal_junctions(runs, graph, project):
    by_node = defaultdict(list)
    for run in runs:
        if len(run.approach.junction) == 2:
            by_node[tuple(np.round(run.approach.road.axis.coords[-1], 6))].append(run)
    candidates = {
        point: group
        for point, group in by_node.items()
        if len(group) == 2 and any(run.shared for run in group)
    }
    if not candidates:
        return
    owners = _motorway_edges(graph)
    upstream, downstream = defaultdict(set), defaultdict(set)
    for start, end in graph.connections("motor"):
        if _at_grade(start) and _at_grade(end):
            downstream[start].add(end)
            upstream[end].add(start)
    nodes = sorted(
        (node for node in upstream.keys() | downstream.keys() if node.cut is None),
        key=lambda node: node.point,
    )
    if not nodes:
        return
    coordinates = project(*np.asarray([geography(node.point) for node in nodes]).T)
    positions = dict(zip(nodes, map(tuple, coordinates.round(6)), strict=True))
    for node in nodes:
        if not (terminals := candidates.get(positions[node])):
            continue
        main, branch = sorted(
            terminals, key=lambda run: (-run.width, not run.shared, run.tags["id"])
        )
        if main.deck is branch.deck or main.toward_deck != branch.toward_deck:
            continue
        forward = main.toward_deck
        arms, trunk = (downstream, upstream) if forward else (upstream, downstream)
        end_spokes = {
            tuple(np.round(run.approach.road.axis.coords[-2], 6)) for run in terminals
        }
        if (
            len(arms[node]) != 2
            or len(trunk[node]) != 1
            or {positions.get(peer) for peer in arms[node]} != end_spokes
        ):
            continue
        (peer,) = trunk[node]
        observed = _trace((node, peer), trunk, _at_grade, owners, reverse=forward)
        route = _course(observed, owners, project)
        if route is None or any(
            carriageway_width(dict(owners[a, b][2])) != main.width
            for a, b in pairwise(observed)
        ):
            continue
        yield RoadTerminalJunction(main, branch, route)
