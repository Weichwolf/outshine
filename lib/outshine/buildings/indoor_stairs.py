"""Fit indoor stairways between levelled contacts on original OSM nodes."""

from collections import defaultdict
from math import isfinite

import numpy as np
from shapely.geometry import LineString

from outshine.transport.route_graph import NON_PUBLIC
from outshine.transport.stairs import fit_counted_stairway


def _floor(value):
    try:
        level = float(value)
    except (TypeError, ValueError):
        return None
    return level if isfinite(level) else None


def _public(tags):
    foot = tags.get("foot")
    return foot not in NON_PUBLIC and (
        tags.get("access") not in NON_PUBLIC or foot in {"yes", "designated"}
    )


def _corridor_contacts(ways):
    contacts = defaultdict(set)
    for way in ways:
        tags = way["tags"]
        level = _floor(tags.get("level"))
        kind = tags.get("highway")
        if level is None or not _public(tags):
            continue
        if kind != "corridor" and (
            kind not in {"footway", "pedestrian"} or tags.get("indoor") != "yes"
        ):
            continue
        for node in way["nodes"]:
            contacts[node].add(level)
    return contacts


def plan_indoor_stairs(
    nodes,
    ways,
    landings,
    project,
    *,
    width,
    minimum_going,
    riser_range,
    material="sidewalk",
):
    """Return flights whose tagged levels agree with their supplied landing heights."""
    ways = tuple(ways)
    contacts = _corridor_contacts(ways)
    flights = {}
    for way in ways:
        tags = way["tags"]
        if (
            tags.get("highway") != "steps"
            or tags.get("indoor") != "yes"
            or not _public(tags)
        ):
            continue
        levels = [_floor(value) for value in str(tags.get("level", "")).split(";")]
        count = str(tags.get("step_count", ""))
        ends = way["nodes"]
        if (
            len(ends) != 2
            or not count.isascii()
            or not count.isdecimal()
            or len(levels) != 2
            or None in levels
            or levels[0] == levels[1]
        ):
            continue
        endpoint_levels = [contacts[node].intersection(levels) for node in ends]
        if any(len(options) != 1 for options in endpoint_levels):
            continue
        keys = tuple(
            (node, next(iter(options)))
            for node, options in zip(ends, endpoint_levels, strict=True)
        )
        if keys[0][1] == keys[1][1] or any(key not in landings for key in keys):
            continue
        if any(node not in nodes for node in ends):
            continue
        elevations = tuple(landings[key] for key in keys)
        rise = elevations[1] - elevations[0]
        if rise * (keys[1][1] - keys[0][1]) <= 0:
            continue
        direction = tags.get("incline")
        if direction in {"up", "down"} and (direction == "up") != (rise > 0):
            continue
        line = LineString(project(*np.asarray([nodes[node] for node in ends]).T))
        flight = fit_counted_stairway(
            line,
            width,
            elevations,
            int(count),
            material,
            minimum_going=minimum_going,
            riser_range=riser_range,
        )
        if flight is not None:
            flights[way["id"]] = flight
    return flights
