from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import shapely

from outshine.terrain.ground_surface import route_area

from .road_grades import carriageway_width
from .route_class import route_directions


@dataclass(frozen=True, slots=True)
class BusLane:
    axis: shapely.LineString
    width: float
    owners: frozenset[int]
    paint_tags: dict | None = None
    strip: shapely.Geometry = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "strip", route_area(self.axis, self.width))


def directed_bus_routes(routes):
    for axis, tags in routes:
        if (
            axis.geom_type == "LineString"
            and not axis.is_empty
            and axis.is_simple
            and tags.get("class") == "busway"
            and tags.get("id") is not None
            and len(directions := route_directions(tags)) == 1
        ):
            yield (axis if directions[0] == 1 else axis.reverse()), tags, id(axis)


def mapped_bus_lanes(routes, layer):
    lanes = {}
    for axis, tags, owner in routes:
        if tags.get("layer", 1) != layer:
            continue
        key = tags["id"], axis.wkb
        _, _, owners = lanes.setdefault(key, (axis, carriageway_width(tags), set()))
        owners.add(owner)
    if len(lanes) == 2 and len({key[0] for key in lanes}) == 2:
        return tuple(
            BusLane(axis, width, frozenset(owners))
            for axis, width, owners in lanes.values()
        )
    return ()


def connected_bus_lanes(routes, layer, contact):
    incoming, outgoing = defaultdict(dict), defaultdict(dict)
    for axis, tags, owner in routes:
        if tags.get("layer", 1) != layer:
            continue
        width = carriageway_width(tags)
        access = tuple(
            tags.get(key) for key in ("access", "motor_vehicle", "bus", "psv")
        )
        for node, ends in ((axis.coords[0], outgoing), (axis.coords[-1], incoming)):
            if contact.covers(shapely.Point(node)):
                way = tags["id"], axis.wkb, width, access
                _, _, owners = ends[node].setdefault(way, (axis, tags, set()))
                owners.add(owner)
    endpoints = []
    lanes = []
    for node in sorted(incoming.keys() & outgoing.keys()):
        if len(incoming[node]) != 1 or len(outgoing[node]) != 1:
            continue
        ((first, (arrival, first_tags, first_owners)),) = incoming[node].items()
        ((second, (departure, second_tags, second_owners)),) = outgoing[node].items()
        if first[0] == second[0] or first[2:] != second[2:]:
            continue
        inbound = np.subtract(node, arrival.coords[-2])
        outbound = np.subtract(departure.coords[1], node)
        if inbound @ outbound < 0.95 * np.linalg.norm(inbound) * np.linalg.norm(
            outbound
        ):
            continue
        axis = shapely.LineString([*arrival.coords, *departure.coords[1:]])
        if axis.is_simple:
            endpoints.append(node)
            paint = (
                first_tags
                if all(
                    first_tags.get(key) == second_tags.get(key)
                    for key in ("surface", "lane_markings", "lanes")
                )
                else None
            )
            lanes.append(
                BusLane(axis, first[2], frozenset(first_owners | second_owners), paint)
            )
    return tuple(lanes), np.asarray(endpoints)
