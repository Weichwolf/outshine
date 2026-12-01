"""Fit indoor stairways between levelled contacts on original OSM nodes."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

import numpy as np
from shapely.geometry import LineString

from outshine.architecture.buildings.escalators import DEFAULT_ESCALATOR_PROFILE, fit_escalator
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.stairs import Stairway, fit_counted_stairway


@dataclass(frozen=True, slots=True)
class IndoorEscalator:
    flight: Stairway
    start: tuple[int, float]
    end: tuple[int, float]
    conveying: str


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


def corridor_level(tags):
    kind = tags.get("highway")
    indoor = kind == "corridor" or (
        kind in {"footway", "pedestrian"} and tags.get("indoor") == "yes"
    )
    return _floor(tags.get("level")) if indoor and _public(tags) else None


def _corridor_contacts(ways):
    contacts = defaultdict(set)
    for way in ways:
        level = corridor_level(way["tags"])
        if level is None:
            continue
        for node in way["nodes"]:
            contacts[node].add(level)
    return contacts


def _landed_flights(nodes, ways, landings, project):
    ways = tuple(ways)
    contacts = _corridor_contacts(ways)
    for way in ways:
        tags = way["tags"]
        if (
            tags.get("highway") != "steps"
            or tags.get("indoor") != "yes"
            or not _public(tags)
        ):
            continue
        levels = [_floor(value) for value in str(tags.get("level", "")).split(";")]
        ends = way["nodes"]
        if (
            len(ends) != 2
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
        yield (
            way,
            LineString(project(*np.asarray([nodes[node] for node in ends]).T)),
            keys,
            elevations,
        )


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
    flights = {}
    for way, line, _, elevations in _landed_flights(nodes, ways, landings, project):
        tags = way["tags"]
        count = str(tags.get("step_count", ""))
        if (
            tags.get("conveying") not in {None, "no"}
            or not count.isascii()
            or not count.isdecimal()
        ):
            continue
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


def plan_indoor_escalators(
    nodes, ways, landings, project, *, width, profile=DEFAULT_ESCALATOR_PROFILE
):
    flights = {}
    for way, line, (start, end), elevations in _landed_flights(
        nodes, ways, landings, project
    ):
        conveying = way["tags"].get("conveying")
        if conveying not in {
            "yes",
            "forward",
            "backward",
            "reversible",
        }:
            continue
        if (flight := fit_escalator(line, width, elevations, profile)) is not None:
            flights[way["id"]] = IndoorEscalator(flight, start, end, conveying)
    return flights
