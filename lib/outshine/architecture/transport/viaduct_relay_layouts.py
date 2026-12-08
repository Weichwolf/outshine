"""Lay out layered approaches and their shared viaduct junctions."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import route_area

from .bridge_approaches import DESIGN_TIE_IN_M, road_tie_in
from .bridge_passages import GRADE_CHANGE_PER_M
from .bridges import ROAD_GUARD_SHOULDER_M
from .road_bridges import APPROACH_SLOPE_SAMPLE_M
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_tiles import geography
from .viaduct_ramp_layout import RampLayout, RampWidening, first_walking_crossing

CONTACT_M = 3e-6


@dataclass(frozen=True, slots=True)
class _LayeredRoad:
    nodes: tuple
    bridge: shapely.LineString
    road: shapely.LineString
    tags: dict
    receiving_start_m: float = 0.0
    receiver: tuple[int, shapely.LineString] | None = None
    widening: RampWidening | None = None


def _metric_line(nodes, project):
    return shapely.LineString(
        project(*np.asarray([geography(n.point) for n in nodes]).T)
    )


def layered_ramp_groups(source, deck, graph, relay_landings):
    bridge_ends = defaultdict(list)
    for path in graph.bridge_road_paths:
        if path.attributes.kind not in GRADE_LIMITS or path.attributes.domain[1:3] != (
            deck.outline_layer,
            "bridge",
        ):
            continue
        for nodes in (path.nodes, path.nodes[::-1]):
            bridge_ends[nodes[-1]].append(nodes)
    roads = []
    for relay in graph.road_bridge_relays:
        choices = bridge_ends[relay.bridge]
        tags = dict(relay.tags)
        if len(choices) != 1 or tags.get("class") not in GRADE_LIMITS:
            continue
        (nodes,) = choices
        endpoint = shapely.Point(source.metric(*geography(relay.bridge.point)))
        width = carriageway_width(tags)
        if not deck.footprint.dwithin(endpoint, width / 2):
            continue
        road = _metric_line(relay.course, source.metric)
        receiving_start, receiver, widening = 0.0, None, None
        if relay.ground_next is not None:
            point = np.asarray(source.metric(*geography(relay.terminal.point))).reshape(
                2
            )
            contact = relay_landings.get(
                (relay.bridge.domain[1], tuple(np.round(point, 6)))
            )
            ground = contact.road if contact is not None else None
            if (
                ground is None
                or ground.width < width - CONTACT_M
                or ground.grade < GRADE_LIMITS[tags["class"]]
            ):
                continue
            tail = road_tie_in(ground.axis, ground.width, DESIGN_TIE_IN_M)
            if tail is None:
                continue
            receiving_start, receiver = road.length, (relay.course[0].domain[1], road)
            road = _join(road, tail)
            if ground.width > width + CONTACT_M:
                widening = RampWidening(road, tail, width, ground.width)
        roads.append(
            _LayeredRoad(
                nodes,
                _metric_line(nodes, source.metric),
                road,
                tags,
                receiving_start,
                receiver,
                widening,
            )
        )

    branches = defaultdict(list)
    for i, branch in enumerate(roads):
        junction = branch.nodes[0]
        coordinate = shapely.Point(branch.bridge.coords[0])
        parents = sorted(
            (parent.bridge.length - parent.bridge.project(coordinate), j)
            for j, parent in enumerate(roads)
            if i != j and junction in parent.nodes[1:-1]
        )
        if parents and (len(parents) == 1 or parents[1][0] - parents[0][0] > CONTACT_M):
            branches[parents[0][1]].append(i)
    attached = {children[0] for children in branches.values() if len(children) == 1}
    for i, parent in enumerate(roads):
        if i in attached:
            continue
        children = branches[i]
        if len(children) <= 1:
            yield (parent, *(roads[j] for j in children))


def _join(a, b):
    return shapely.remove_repeated_points(
        shapely.LineString([*a.coords, *b.coords]), tolerance=CONTACT_M
    )


def relay_layouts(source, deck, group):
    trunk, *branches = group
    rims = [carriageway_width(row.tags) + 2 * ROAD_GUARD_SHOULDER_M for row in group]
    grade = GRADE_LIMITS[trunk.tags["class"]]
    band = APPROACH_SLOPE_SAMPLE_M
    transition = grade / GRADE_CHANGE_PER_M
    seats = []
    for row, rim in zip(group, rims, strict=True):
        crossing = first_walking_crossing(source, row.road, rim)
        nearest = min(
            row.road.length - rim, crossing if crossing is not None else row.road.length
        )
        if nearest <= max(2 * band, row.receiving_start_m + band):
            return
        seats.append(nearest - band)
    toes = tuple(
        route_area(substring(row.road, at, row.road.length), rim)
        for row, at, rim in zip(group, seats, rims, strict=True)
    )
    junction = (
        shapely.Point(branches[0].bridge.coords[0]) if branches else shapely.Point()
    )
    seam = trunk.bridge.project(junction) if branches else trunk.bridge.length
    target = np.array(
        [
            row.road.interpolate(at).coords[0]
            for row, at in zip(group, seats, strict=True)
        ]
    )
    root_position = shapely.get_coordinates(trunk.bridge.interpolate(seam))
    reach = np.array(
        [
            seats[0] + trunk.bridge.length - seam,
            *(
                at + row.bridge.length
                for row, at in zip(branches, seats[1:], strict=True)
            ),
        ]
    )
    rise = deck.height(root_position)[0] - source.height(target)
    start = max(2 * band, float(np.max(rise / grade + transition - reach)))
    stop = min(seam, start + 2 * transition)
    if stop < start:
        return
    ground = tuple(row.road for row in group)
    for head in np.unique(np.r_[np.arange(start, stop, rims[0]), stop]):
        upper = substring(trunk.bridge, seam - head, seam)
        root = route_area(substring(upper, 0, band), rims[0])
        if branches:
            parent_end = substring(trunk.bridge, seam, trunk.bridge.length)
            legs = (
                _join(parent_end, trunk.road),
                *(_join(row.bridge, row.road) for row in branches),
            )
            axes = (upper, *legs)
            tags = (trunk.tags, *(row.tags for row in group))
            profiles = (
                upper,
                *(
                    substring(axis, 0, axis.length - row.road.length + at + band)
                    for axis, row, at in zip(legs, group, seats, strict=True)
                ),
            )
        else:
            course = _join(upper, trunk.road)
            axes, tags = (course,), (trunk.tags,)
            profiles = (substring(course, 0, upper.length + seats[0] + band),)
        if all(axis.is_simple for axis in axes):
            yield RampLayout(
                tuple(zip(axes, tags, strict=True)),
                ground,
                axes,
                root,
                toes,
                junction,
                0.0,
                profiles,
                relayered_axes=tuple(
                    row.receiver for row in group if row.receiver is not None
                ),
                widenings=tuple(
                    row.widening for row in group if row.widening is not None
                ),
            )
