"""Match carried tram routes to bridge decks and connected bank approaches."""

from collections import defaultdict

import shapely

TRAM_BODY_WIDTH_M = 2.4
TRAM_SIDE_CLEARANCE_M = 0.2
TRACK_ENVELOPE_M = TRAM_BODY_WIDTH_M + 2 * TRAM_SIDE_CLEARANCE_M
TRAM_BED_WIDTH_M = 2.04
TRAM_GRADE_LIMIT = 0.06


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


def tram_network(features):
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
    return carried, neighbors


def _linked_chains(network, layer, footprint, minimum):
    carried, neighbors = network
    for line in carried.get(layer, ()):
        if line.intersection(footprint).length <= max(minimum, line.length / 2):
            continue
        a = bank_route(line.coords[0], layer, neighbors)
        b = bank_route(line.coords[-1], layer, neighbors)
        if a is None or b is None:
            continue
        yield line, [*(shapely.reverse(part) for part in reversed(a)), line, *b]


def _course(chain):
    return shapely.LineString(
        [*chain[0].coords, *(xy for part in chain[1:] for xy in part.coords[1:])]
    )


def linked_tram_routes(network, layer, footprint, minimum=0):
    for line, chain in _linked_chains(network, layer, footprint, minimum):
        yield line, _course(chain)


def water_tram_links(features, crossings):
    """Keep both bank leads for paving, only the span and raised links for routing."""
    if not crossings:
        return
    network = tram_network(features)
    for crossing in crossings:
        for _, chain in _linked_chains(
            network, crossing.layer, crossing.footprint, crossing.span.length / 2
        ):
            yield crossing, _course(chain), _course(chain[1:-1])
