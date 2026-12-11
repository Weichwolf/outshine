"""Find the stacked pavement contacts affected by a local road fit."""

from collections import defaultdict
from dataclasses import dataclass

import shapely

from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .crossing_profiles import ProfileJoin


@dataclass(frozen=True, slots=True)
class PavementOverlap:
    first: int
    second: int
    area: shapely.Polygon


@dataclass(frozen=True, slots=True)
class RoadProfileContacts:
    members: tuple[int, ...]
    overlaps: tuple[PavementOverlap, ...]
    joins: tuple[ProfileJoin, ...]


def road_span_joins(span_seams):
    edges = [(i, line) for i, seams in enumerate(span_seams) for line in seams]
    index = shapely.STRtree([line for _, line in edges])
    for j, (first, edge) in enumerate(edges):
        for i in sorted(index.query(edge, "intersects")):
            second, other = edges[i]
            if i <= j or first == second:
                continue
            for line in shapely.get_parts(edge.intersection(other)):
                if line.geom_type == "LineString" and line.length > CONTACT_TOLERANCE_M:
                    yield ProfileJoin(first, second, line)


def affected_road_contacts(footprints, joins, seed, adjustable):
    """Traverse shared edges and area overlaps through adjustable pavements."""
    if seed not in adjustable:
        raise ValueError("the road profile seed must be adjustable")
    footprints = tuple(footprints)
    index = shapely.STRtree(footprints)
    seams = defaultdict(list)
    neighbors = defaultdict(set)
    for join in joins:
        first, second = sorted((join.first, join.second))
        seams[first, second].append(ProfileJoin(first, second, join.contact))
        neighbors[first].add(second)
        neighbors[second].add(first)

    reached = {seed}
    pending = [seed]
    pairs = set()
    crossings, attached = [], []
    while pending:
        first = pending.pop()
        footprint = footprints[first]
        touching = neighbors[first].union(index.query(footprint, "intersects"))
        touching.discard(first)
        for second in sorted(map(int, touching)):
            pair = (first, second) if first < second else (second, first)
            if pair in pairs:
                continue
            pairs.add(pair)
            shared = seams.get(pair, ())
            overlaps = tuple(
                area
                for area in polygons(footprint.intersection(footprints[second]))
                if area.area > CONTACT_TOLERANCE_M**2
            )
            if not (shared or overlaps):
                continue
            crossings.extend(PavementOverlap(*pair, area) for area in overlaps)
            attached.extend(shared)
            if second not in reached and second in adjustable:
                pending.append(second)
            reached.add(second)
    return RoadProfileContacts(
        tuple(sorted(reached)), tuple(crossings), tuple(attached)
    )
