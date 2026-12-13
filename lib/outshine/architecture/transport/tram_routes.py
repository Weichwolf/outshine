"""Match carried tram routes to bridge decks and connected bank approaches."""

from collections import defaultdict

import numpy as np
import shapely

TRAM_BODY_WIDTH_M = 2.4
TRAM_SIDE_CLEARANCE_M = 0.2
TRACK_ENVELOPE_M = TRAM_BODY_WIDTH_M + 2 * TRAM_SIDE_CLEARANCE_M
TRAM_BED_WIDTH_M = 2.04
TRAM_GRADE_LIMIT = 0.06


def _ground_lead(lines):
    """A tile cut can duplicate an approach up to a rounded last point."""
    if len(lines) < 2:
        return next(iter(lines), None)
    from .tram_curves import MAXIMUM_SHIFT_M

    longest = max(lines, key=lambda line: line.length)
    coords = longest.coords
    for line in lines:
        if line is longest:
            continue
        end = len(line.coords) - 1
        if end < 2 or end >= len(coords) or line.coords[:-1] != coords[:end]:
            return None
        segment = shapely.LineString(coords[end - 1 : end + 1])
        tip = shapely.Point(line.coords[-1])
        if not 0 < segment.project(tip) < segment.length or not segment.dwithin(
            tip, MAXIMUM_SHIFT_M
        ):
            return None
    return longest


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
            lead = None if elevated else _ground_lead(ground)
            return None if lead is None else [*route, lead]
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


def _bank_alignment(chain, link, footprint):
    """Clamp the bridge spline to both street tangents and retain raised waypoints."""
    from .road_connection import MAXIMUM_SECTIONS, spline_road_connection
    from .tram_curves import CHORD_ERROR_M, MAXIMUM_SHIFT_M, MINIMUM_RADIUS_M

    # Intermediate knots keep a short turn from bowing an entire long span.
    if link.length >= MAXIMUM_SECTIONS * MINIMUM_RADIUS_M:
        return link
    xy = np.asarray(link.segmentize(MINIMUM_RADIUS_M).coords)
    stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    tangents = [xy[0] - chain[0].coords[-2], chain[-1].coords[1] - xy[-1]]
    curve = spline_road_connection(
        stations,
        xy,
        tangents,
        minimum_radius_m=MINIMUM_RADIUS_M,
        error_m=CHORD_ERROR_M,
    )
    if curve is None or curve.hausdorff_distance(link) > MAXIMUM_SHIFT_M:
        return link
    contacts = link.intersection(footprint.boundary).union(link.boundary)
    sides = footprint.boundary.difference(contacts.buffer(TRAM_BED_WIDTH_M))
    if curve.dwithin(sides, TRAM_BED_WIDTH_M / 2):
        return link
    return curve


def water_tram_links(features, crossings):
    """Keep both bank leads for paving, only the span and raised links for routing."""
    if not crossings:
        return
    network = tram_network(features)
    for crossing in crossings:
        chains = [
            chain
            for _, chain in _linked_chains(
                network, crossing.layer, crossing.footprint, crossing.span.length / 2
            )
        ]
        links = [_course(chain[1:-1]) for chain in chains]
        curves = [
            _bank_alignment(chain, link, crossing.footprint)
            for chain, link in zip(chains, links, strict=True)
        ]
        # Test against both possible alignments so input order cannot decide clearance.
        index = shapely.STRtree(links + curves)
        for i, chain in enumerate(chains):
            nearby = index.query(curves[i], "dwithin", TRAM_BED_WIDTH_M)
            selected = links[i] if np.any(nearby % len(links) != i) else curves[i]
            yield crossing, _course((chain[0], selected, chain[-1])), selected
