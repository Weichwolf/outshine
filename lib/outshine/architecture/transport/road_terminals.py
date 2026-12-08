"""Associate paved deck terminals with their observed ground routes."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import chain, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_approaches import DESIGN_TIE_IN_M, BridgeApproach
from .road_forks import (
    ForkCourse,
    _at_grade,
    _course,
    _deck_exit,
    _motorway_edges,
    _outdoor_deck,
    _trace,
)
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
    elevated_sections: tuple[tuple[int, int, shapely.LineString], ...] = ()
    return_crossing: shapely.Point | None = None
    intervening_ground: tuple[tuple[int, int, shapely.LineString], ...] = ()

    @property
    def replaced_deck_sections(self):
        if self.elevated_sections:
            return self.elevated_sections
        return tuple(
            (self.tags["id"], self.deck.outline_layer, part)
            for part in shapely.get_parts(self.seat.difference(self.deck.footprint))
            if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
        )


@dataclass(frozen=True, slots=True)
class RoadTerminalJunction:
    main: RoadTerminalRun
    branch: RoadTerminalRun
    trunk: ForkCourse


def mapped_road_terminals(
    source, decks, extent, *, returning_only=False, include_interrupted=False
):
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
    if len(carried) < (1 if returning_only else 2):
        return
    portals, _ = source.road_bridge_context
    seen = set()
    direct = []
    pavements = defaultdict(list)
    shared_decks = set()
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
        if shared:
            shared_decks.add(id(deck))
        for way in {tags["id"] for _, tags in roads}:
            pavements[way, deck.outline_layer].append(deck)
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
                    direct.append(
                        RoadTerminalRun(
                            deck,
                            tags,
                            width,
                            substring(inside, 0, entry + min(run / 2, 2 * width)),
                            approach,
                            shared,
                            inward == direction,
                        )
                    )
    if not returning_only:
        yield from direct
    graph = getattr(source, "road_bridge_graph", None)
    if graph is not None:
        yield from _extended_terminals(
            direct,
            portals,
            graph,
            source.metric,
            pavements,
            shared_decks,
            extent,
            returning_only=returning_only,
        )
        if include_interrupted:
            yield from _extended_terminals(
                direct,
                portals,
                graph,
                source.metric,
                pavements,
                shared_decks,
                extent,
                returning_only=False,
                interrupted=True,
            )


def _return_crossing(seat, ground, width):
    mouth = shapely.Point(seat.coords[0])
    contacts = [
        part
        for part in shapely.get_parts(seat.intersection(ground))
        if not part.is_empty and part.distance(mouth) > width
    ]
    if len(contacts) == 1 and contacts[0].geom_type == "Point":
        return contacts[0]
    return None


def _extended_terminals(
    direct,
    approaches,
    graph,
    project,
    pavements,
    shared,
    extent,
    *,
    returning_only,
    interrupted=False,
):
    resolved = {(id(run.approach), run.toward_deck) for run in direct}
    candidates = defaultdict(list)
    for run in direct:
        if len(run.approach.junction) == 2:
            point = tuple(np.round(run.approach.road.axis.coords[-1], 6))
            candidates[point, run.toward_deck].append(run)
    missing = {
        key: group[0]
        for key, group in candidates.items()
        if len(group) == 1 and group[0].shared
    }
    if not (returning_only or missing or interrupted):
        return
    owners = _motorway_edges(graph)
    upstream, downstream = defaultdict(set), defaultdict(set)
    for a, b in graph.connections("motor"):
        if interrupted or (_outdoor_deck(a) and _outdoor_deck(b)):
            downstream[a].add(b)
            upstream[b].add(a)
    for portal in graph.portals:
        node = portal.structure
        if not (_at_grade(portal.ground) and _outdoor_deck(node) and node.cut is None):
            continue
        entering = "motor" in portal.enter_modes
        leaving = "motor" in portal.exit_modes
        if entering == leaving:
            continue
        mouth = project(*geography(node.point))[0]
        if not extent.covers(shapely.Point(mouth)):
            continue
        layer = node.domain[1]
        if interrupted and layer <= 0:
            continue
        approach = approaches.get((layer, tuple(mouth.round(6))))
        if approach is None or approach.road is None:
            continue
        if returning_only or interrupted:
            if (id(approach), entering) in resolved:
                continue
        else:
            key = tuple(np.round(approach.road.axis.coords[-1], 6)), entering
            present = missing.get(key)
            if (
                len(approach.junction) != 2
                or present is None
                or approach is present.approach
            ):
                continue
        width = approach.road.width
        neighbors = downstream if entering else upstream
        peers = [n for n in neighbors[node] if n.point == portal.structure_next]
        if len(peers) != 1:
            continue
        (peer,) = peers

        def belongs(n, domain=node.domain):
            return n.cut is None and (
                n.domain == domain or (interrupted and _at_grade(n))
            )

        nodes = _trace((node, peer), neighbors, belongs, owners, reverse=leaving)
        course = _course(nodes, owners, project)
        if course is None:
            continue
        if leaving:
            course = ForkCourse(
                course.axis.reverse(),
                tuple(
                    (way, level, segment.reverse())
                    for way, level, segment in reversed(course.sections)
                ),
                course.nodes[::-1],
            )
        seat = _deck_exit(course, pavements, width)
        if seat is None:
            continue
        if interrupted and (
            seat.axis.length > 2 * DESIGN_TIE_IN_M
            or not _unbranched_seat(course, seat.axis, project, upstream, downstream)
        ):
            continue
        crossing = None
        if returning_only:
            crossing = _return_crossing(seat.axis, approach.road.axis, width)
            if crossing is None:
                continue
        (way, _, tags) = owners[(node, peer) if entering else (peer, node)]
        row = dict(tags) | {"id": way, "layer": layer}
        if carriageway_width(row) != width:
            continue
        deck = seat.deck
        outside = seat.axis.difference(deck.pavement)
        if outside.geom_type != "LineString" or outside.length <= CONTACT_TOLERANCE_M:
            continue
        reach = outside.buffer(CONTACT_TOLERANCE_M)
        sections = tuple(
            (way, layer, part)
            for way, layer, segment in course.sections
            for part in shapely.get_parts(
                segment.intersection(reach).difference(deck.pavement)
            )
            if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
        )
        ground_sections = (
            tuple(row for row in sections if row[1] == 0) if interrupted else ()
        )
        if sections and bool(ground_sections) == interrupted:
            yield RoadTerminalRun(
                deck,
                row,
                width,
                seat.axis,
                approach,
                id(deck) in shared,
                entering,
                tuple(row for row in sections if row[1] != 0)
                if interrupted
                else sections,
                crossing,
                ground_sections,
            )


def _unbranched_seat(course, seat, project, upstream, downstream):
    for node in course.nodes[1:]:
        point = project(*geography(node.point))[0]
        if not shapely.dwithin(seat, shapely.Point(point), CONTACT_TOLERANCE_M):
            break
        if len(upstream[node]) != 1 or len(downstream[node]) != 1:
            return False
    return True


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
        if main.toward_deck != branch.toward_deck:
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
