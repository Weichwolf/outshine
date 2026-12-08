from collections import defaultdict
from dataclasses import dataclass

import shapely

from .route_graph import NON_PUBLIC


@dataclass(frozen=True)
class WalkObservation:
    line: shapely.LineString
    way: int
    layer: int
    stairs: bool


def walk_observations(features, footprint):
    ways = set()
    areas = defaultdict(list)
    coverage = footprint.buffer(2e-6)
    for name, geometry, tags in features:
        layer = tags.get("layer") or 0
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or layer <= 0
            or tags.get("id") is None
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not geometry.intersects(footprint)
        ):
            continue
        kind = tags.get("subclass")
        for part in shapely.get_parts(shapely.set_precision(geometry, 1e-6)):
            if part.is_empty or not coverage.covers(part):
                continue
            if part.geom_type == "Polygon" and kind == "pedestrian":
                areas[layer].append((tags["id"], layer, part))
            elif (
                part.geom_type == "LineString"
                and part.is_simple
                and kind
                in {
                    "pedestrian",
                    "footway",
                    "steps",
                }
            ):
                ways.add(
                    WalkObservation(
                        shapely.normalize(part), tags["id"], layer, kind == "steps"
                    )
                )
    return ways, areas


def bus_access_routes(features, deck, platforms):
    observations, areas = walk_observations(features, deck.footprint)
    steps, paths = defaultdict(set), defaultdict(set)
    for way in observations:
        for endpoint in (way.line.coords[0], way.line.coords[-1]):
            if way.stairs:
                steps[endpoint, way.layer].add(way)
            else:
                paths[endpoint].add(way)
    linked = defaultdict(list)
    for platform in platforms:
        for way in observations:
            if (
                way.stairs
                or way.way != platform.source_way
                or way.layer != platform.source_layer
                or not way.line.intersects(platform.footprint)
            ):
                continue
            for point in (way.line.coords[0], way.line.coords[-1]):
                candidates = steps.get((point, way.layer), ())
                if len(candidates) != 1:
                    continue
                (stair,) = candidates
                line = (
                    stair.line
                    if stair.line.coords[-1] == point
                    else stair.line.reverse()
                )
                toe = line.coords[0]
                lower = [route for route in paths[toe] if 0 < route.layer < stair.layer]
                if len(lower) == 1:
                    linked[lower[0]].append((stair, line, way, platform))
    for route, links in sorted(
        linked.items(), key=lambda item: (item[0].layer, item[0].way, item[0].line.wkb)
    ):
        if len(links) != 2 or len({line.coords[0] for _, line, _, _ in links}) != 2:
            continue
        claims = tuple(
            claim
            for claim in areas.get(route.layer, ())
            if claim[2].intersects(route.line)
        )
        area = shapely.union_all([polygon for _, _, polygon in claims])
        if area.buffer(2e-6).covers(route.line):
            yield (
                route,
                area,
                claims,
                tuple(sorted(links, key=lambda item: item[1].coords[0])),
            )
