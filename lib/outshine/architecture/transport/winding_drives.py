"""Trace directed service drives with a grade-separated return."""

from dataclasses import dataclass

import shapely
from shapely.ops import substring


@dataclass(frozen=True, slots=True)
class WindingDrive:
    turn: shapely.LineString
    legs: tuple[tuple[shapely.LineString, dict], ...]


def winding_drives(transport):
    """Find unambiguous one-way runs from a lower portal to its overpass."""
    roads = {}
    outgoing = {}
    for geom, tags in transport:
        if tags.get("class") != "service":
            continue
        direction = tags.get("oneway")
        for line in shapely.get_parts(geom):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            if direction in (-1, "-1", "reverse"):
                line = line.reverse()
            elif direction not in (1, "1", "yes", "true"):
                for point in (line.coords[0], line.coords[-1]):
                    outgoing.setdefault(point, set()).add(None)
                continue
            roads[line] = tags
            outgoing.setdefault(line.coords[0], set()).add(line)
    for portal, properties in roads.items():
        if properties.get("brunnel") != "tunnel":
            continue
        chain = [portal]
        seen = {portal}
        while len(candidates := outgoing.get(chain[-1].coords[-1], ())) == 1:
            line = next(iter(candidates))
            if line is None or line in seen:
                break
            if roads[line].get("brunnel") == "bridge" and line.crosses(portal):
                crossing = line.intersection(portal)
                if crossing.geom_type == "Point":
                    turn = shapely.LineString(
                        [
                            crossing.coords[0],
                            *substring(
                                portal, portal.project(crossing), portal.length
                            ).coords[1:],
                            *(point for leg in chain[1:] for point in leg.coords[1:]),
                            *substring(line, 0, line.project(crossing)).coords[1:-1],
                            crossing.coords[0],
                        ]
                    )
                    if turn.is_ring:
                        legs = [*chain, line]
                        exits = outgoing.get(line.coords[-1], ())
                        if len(exits) == 1:
                            exit_line = next(iter(exits))
                            if exit_line is not None and exit_line not in seen:
                                legs.append(exit_line)
                        yield WindingDrive(
                            turn, tuple((leg, roads[leg]) for leg in legs)
                        )
                break
            seen.add(line)
            chain.append(line)
