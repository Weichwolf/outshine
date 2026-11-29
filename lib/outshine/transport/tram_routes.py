"""Match carried tram routes to bridge decks and connected bank approaches."""

from collections import defaultdict

import shapely

TRAM_BED_WIDTH_M = 2.04


def bank_route(port, layer, neighbors):
    route = []
    visited = {port}
    while True:
        candidates = [
            (line, level)
            for line, level in neighbors[port]
            if line.coords[-1] not in visited
        ]
        elevated = [line for line, level in candidates if level == layer and layer != 0]
        ground = [line for line, level in candidates if level == 0]
        if len(elevated) != 1:
            if elevated or len(ground) != 1:
                return None
            return [*route, ground[0]]
        line = elevated[0]
        route.append(line)
        port = line.coords[-1]
        visited.add(port)


def tram_routes(features, crossings):
    carried, neighbors = {}, defaultdict(list)
    seen = set()
    for name, shape, tags in features:
        if name != "transportation" or tags.get("subclass") != "tram":
            continue
        bridge = tags.get("brunnel")
        if bridge not in (None, "bridge"):
            continue
        layer = tags.get("layer", 1 if bridge else 0)
        for line in shapely.get_parts(shape):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            key = shapely.normalize(line), layer, bridge
            if key in seen:
                continue
            seen.add(key)
            if bridge:
                carried.setdefault(layer, []).append(line)
            else:
                neighbors[line.coords[0]].append((line, layer))
                neighbors[line.coords[-1]].append((shapely.reverse(line), layer))
    result = []
    for crossing in crossings:
        for line in carried.get(crossing.layer, ()):
            if line.intersection(crossing.footprint).length <= max(
                crossing.span.length / 2, line.length / 2
            ):
                continue
            a = bank_route(line.coords[0], crossing.layer, neighbors)
            b = bank_route(line.coords[-1], crossing.layer, neighbors)
            if a is None or b is None:
                continue
            chain = [*(shapely.reverse(part) for part in reversed(a)), line, *b]
            coords = [
                *chain[0].coords,
                *(xy for part in chain[1:] for xy in part.coords[1:]),
            ]
            result.append((crossing, shapely.LineString(coords)))
    return result
