"""Recover elevated parking decks and their mapped road connections."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.terrain.ground_surface import route_area

from .bridge_approaches import extend_carriageway
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import NON_PUBLIC

PARKING_SERVICE = {"parking_aisle", "driveway"}
EXIT_ALIGNMENT_M = 0.45
AISLE_WIDTH_M = 3.4
TWO_WAY_WIDTH_M = 5.5
BAY_WIDTH_M = 2.55
BAY_DEPTH_M = 4.8
BAY_LINE_HALF_WIDTH_M = 0.055


@dataclass(frozen=True)
class ParkingDeckLayout:
    layer: int
    sources: frozenset
    footprint: shapely.Polygon
    elevated: shapely.Geometry
    axes: tuple
    limits: np.ndarray
    anchors: tuple
    mouths: tuple
    extensions: tuple
    cells: tuple
    inferred: tuple


def _keys(line):
    return tuple(map(tuple, np.round(np.asarray(line.coords), 6)))


def _direction(tags):
    value = tags.get("oneway")
    if value in (1, "1", "yes", "true"):
        return 1
    return -1 if value in (-1, "-1", "reverse") else 0


def _components(roads):
    points = defaultdict(list)
    keys = []
    for number, (line, _) in enumerate(roads):
        vertices = _keys(line)
        keys.append(vertices)
        for key in vertices:
            points[key].append(number)
    pending = set(range(len(roads)))
    while pending:
        remaining = [min(pending)]
        pending.remove(remaining[0])
        group = []
        while remaining:
            item = remaining.pop()
            group.append(item)
            for key in keys[item]:
                for neighbor in points[key]:
                    if neighbor in pending:
                        pending.remove(neighbor)
                        remaining.append(neighbor)
        yield [roads[i] for i in sorted(group)]


def _driveway_ports(site):
    aisle_vertices = {
        v
        for line, tags in site
        if tags.get("service") == "parking_aisle"
        for v in _keys(line)
    }
    ports = []
    for line, tags in site:
        if tags.get("service") != "driveway" or tags.get("access") in NON_PUBLIC:
            continue
        start, *_, stop = _keys(line)
        if (start in aisle_vertices) == (stop in aisle_vertices):
            continue
        at_start = stop in aisle_vertices
        key = start if at_start else stop
        direction = _direction(tags)
        inbound = at_start != (direction < 0)
        bidirectional = direction == 0
        ports.append(
            (
                line,
                key,
                at_start,
                inbound or bidirectional,
                not inbound or bidirectional,
            )
        )
    return ports


def _match_host(ports, hosts, approaches, layer):
    for host, tags in hosts:
        if tags.get("access") in NON_PUBLIC:
            continue
        vertices = _keys(host)
        if not any(key in vertices[1:-1] and enters for _, key, _, enters, _ in ports):
            continue
        contacts = [approaches.get((layer, key)) for key in (vertices[0], vertices[-1])]
        reverse = _direction(tags) < 0
        if any(c is None for c in contacts):
            continue
        if not contacts[int(reverse)].entry or not contacts[int(not reverse)].exit:
            continue
        width = carriageway_width(tags)
        yield host, tags, vertices, contacts, width


def _fit_ports(ports, host, host_vertices, candidates):
    inferred, connected = [], {}
    for line, key, at_start, enters, exits in ports:
        if key in host_vertices:
            connected[id(line)] = enters, exits
            continue
        if not exits or enters:
            continue
        point = shapely.Point(key)
        nearby = [
            other for other, _ in candidates if other.dwithin(point, EXIT_ALIGNMENT_M)
        ]
        if len(nearby) != 1 or nearby[0] is not host:
            continue
        station = host.project(point)
        if not 1.0 < station < host.length - 1.0:
            continue
        coords = np.asarray(line.coords)
        head, neighbor = (
            (coords[0], coords[1]) if at_start else (coords[-1], coords[-2])
        )
        target = np.asarray(host.interpolate(station).coords)[0]
        continuation = target - head
        if np.dot(continuation, head - neighbor) <= 0:
            continue
        inferred.append(shapely.LineString([head, target]))
        connected[id(line)] = False, True
    if not any(enter for enter, _ in connected.values()) or not any(
        exit for _, exit in connected.values()
    ):
        return None
    if len(connected) != len(ports):
        return None
    return tuple(inferred)


def _reach(graph, starts):
    reached = set(starts)
    pending = list(reached)
    while pending:
        for target in graph[pending.pop()] - reached:
            reached.add(target)
            pending.append(target)
    return reached


def _directed_circulation(site, ports):
    outgoing, incoming = defaultdict(set), defaultdict(set)
    for line, tags in site:
        if tags.get("access") in NON_PUBLIC:
            continue
        direction = _direction(tags)
        for a, b in pairwise(_keys(line)):
            if direction >= 0:
                outgoing[a].add(b)
                incoming[b].add(a)
            if direction <= 0:
                outgoing[b].add(a)
                incoming[a].add(b)
    aisles = {
        point
        for line, tags in site
        if tags.get("service") == "parking_aisle"
        for point in _keys(line)
    }
    access = _reach(outgoing, (key for _, key, _, enters, _ in ports if enters))
    egress = _reach(incoming, (key for _, key, _, _, exits in ports if exits))
    return aisles.issubset(access & egress)


def _park_layout(site, hosts, approaches, layer, tie_reaches):
    aisles = [line for line, tags in site if tags.get("service") == "parking_aisle"]
    if len(aisles) < 3:
        return None
    cells = tuple(
        shapely.get_parts(
            shapely.polygonize(
                shapely.get_parts(shapely.union_all(aisles, grid_size=1e-6))
            )
        )
    )
    if not cells:
        return None
    ports = _driveway_ports(site)
    if not _directed_circulation(site, ports):
        return None
    matching = list(_match_host(ports, hosts, approaches, layer))
    if len(matching) != 1:
        return None
    host, tags, host_vertices, contacts, width = matching[0]
    inferred = _fit_ports(ports, host, host_vertices, hosts)
    if inferred is None:
        return None
    anchored = extend_carriageway(host, width, contacts, tie_reaches=tie_reaches)
    if anchored is None:
        return None
    axis, anchors, mouths, extensions = anchored
    axes, limits, covers = [], [], []
    for line, properties in site:
        axes.append(line)
        drive = properties.get("service") == "driveway"
        limits.append(0.085 if drive else 0.065)
        directed = _direction(properties) != 0
        covers.append(route_area(line, AISLE_WIDTH_M if directed else TWO_WAY_WIDTH_M))
    covers.extend(route_area(line, AISLE_WIDTH_M) for line in inferred)
    core = shapely.union_all([route_area(host, width), *covers, *cells], grid_size=1e-6)
    turns = shapely.get_coordinates(shapely.union_all([*axes, *inferred]))
    approach_zones = shapely.union_all(shapely.buffer(shapely.points(turns), 5.0))
    eased = core.buffer(1.25).buffer(-1.25).intersection(approach_zones)
    core = core.union(eased, grid_size=1e-6)
    footprint = core.union(route_area(axis, width), grid_size=1e-6)
    if footprint.geom_type != "Polygon" or any(
        edge.difference(footprint.boundary.buffer(5e-6)).length > 1e-4
        for edge in anchors
    ):
        return None
    return ParkingDeckLayout(
        layer,
        frozenset([id(host), *(id(line) for line, _ in site)]),
        footprint,
        core,
        (axis, *axes, *inferred),
        np.array([GRADE_LIMITS[tags["class"]], *limits, *([0.085] * len(inferred))]),
        tuple(anchors),
        tuple(mouths),
        tuple(extensions),
        cells,
        inferred,
    )


def parking_deck_layouts(roads, approaches, *, tie_reaches=None):
    groups, hosts = defaultdict(list), defaultdict(list)
    for line, tags in roads:
        bucket = groups if tags.get("service") in PARKING_SERVICE else hosts
        bucket[tags["layer"]].append((line, tags))
    for layer, lanes in sorted(groups.items()):
        for site in _components(lanes):
            layout = _park_layout(site, hosts[layer], approaches, layer, tie_reaches)
            if layout is not None:
                yield layout


def parking_bay_lines(cells):
    spacing, depth, aisle_margin = BAY_WIDTH_M, BAY_DEPTH_M, 2.8
    for cell in cells:
        ring = np.asarray(cell.minimum_rotated_rectangle.exterior.coords)[:4]
        spans = np.roll(ring, -1, axis=0) - ring
        lengths = np.linalg.norm(spans, axis=1)
        roadward = int(np.argmax(lengths))
        length = lengths[roadward]
        width = lengths[(roadward + 1) % 4]
        if width < 2 * aisle_margin + depth or length < 4 * spacing:
            continue
        origin = ring[roadward]
        axis = spans[roadward] / length
        inside = spans[(roadward + 1) % 4] / width
        offsets = [aisle_margin]
        if width >= 2 * (aisle_margin + depth):
            offsets.append(width - aisle_margin - depth)
        for edge in offsets:
            for along in np.arange(aisle_margin, length - aisle_margin, spacing):
                start = origin + along * axis + edge * inside
                stripe = shapely.LineString([start, start + depth * inside]).buffer(
                    BAY_LINE_HALF_WIDTH_M, cap_style="flat"
                )
                if cell.covers(stripe):
                    yield stripe
