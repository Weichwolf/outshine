"""Replay the pinned Sydney road deck and its directed ground contacts."""

import json
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_tiles import geography
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import indexed_surface_elevations

from .route_review import _assemble

HERE = Path(__file__).parent
CENTRE = (-33.87780455, 151.20081067)
DECK = 10989531732
TWO_WAY = 1724112420
EXIT = 2259086842
SPACING_M = 0.10
PORT_PROBES_M = np.array([0.002, 0.005, 0.010])
BUILDING_CLEARANCE_M = 4.8


def _line(source, nodes):
    coordinates = np.asarray([geography(node.point) for node in nodes]).T
    return shapely.LineString(source.metric(*coordinates))


def _point(source, node):
    return source.metric(*geography(node.point))[0]


def _metrics(axis, read, *, exclude_ends=False):
    start = PORT_PROBES_M[0] if exclude_ends else 0
    stations = np.linspace(
        start, axis.length - start, 1 + int(np.ceil(axis.length / SPACING_M))
    )
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    z = read(xy)
    if not np.isfinite(z).all():
        raise ValueError(
            f"{np.count_nonzero(~np.isfinite(z))} unsupported road samples"
        )
    grade = float(np.max(abs(np.diff(z) / np.diff(stations))))
    if grade > GRADE_LIMITS["secondary"] + 1e-6:
        raise ValueError(f"road grade outside recipe: {grade:.6f}")
    return {
        "length_m": round(axis.length, 4),
        "samples": len(stations),
        "max_grade": round(grade, 6),
    }


def _ground_contact(source, relay, axis, edges, read):
    tails = {
        b if a == relay.terminal else a
        for a, b in edges
        if relay.terminal in (a, b) and a.domain == b.domain
    }
    if not tails:
        raise ValueError("ground contact has no directed street")
    approach = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, axis.length - PORT_PROBES_M)
    )
    before = read(approach)
    if not np.isfinite(before).all():
        raise ValueError("approach pavement missing at the ground contact")
    step = 0.0
    for tail in sorted(tails, key=lambda node: node.point):
        receiver = _line(source, (relay.terminal, tail))
        positions = shapely.get_coordinates(
            shapely.line_interpolate_point(receiver, PORT_PROBES_M)
        )
        after = read(positions)
        if not np.isfinite(after).all():
            raise ValueError("street pavement missing after the ground contact")
        step = max(
            step,
            abs(
                np.polyfit(PORT_PROBES_M, before, 1)[1]
                - np.polyfit(PORT_PROBES_M, after, 1)[1]
            ),
        )
    if step > PAVEMENT_SEAM_M:
        raise ValueError(f"ground contact step {step:.6f} m")
    return {"street_arms": len(tails), "max_port_step_m": round(step, 7)}


def _paths(source, ends, edges):
    graph = defaultdict(list)
    for a, b in edges:
        if a.domain[1:3] == b.domain[1:3] == (1, "bridge"):
            graph[a].append(b)
    for name, start in ends.items():
        came_from = {start: None}
        todo = deque([start])
        while todo:
            parent = todo.popleft()
            for node in graph[parent]:
                if node not in came_from:
                    came_from[node] = parent
                    todo.append(node)
        for dest, goal in ends.items():
            if name == dest or goal not in came_from:
                continue
            path = [goal]
            while (parent := came_from[path[-1]]) is not None:
                path.append(parent)
            yield (name, dest), _line(source, path[::-1])


def _way_geometries(source):
    ids = {TWO_WAY, EXIT}
    return {
        way: shapely.union_all(
            [
                shape
                for layer, shape, tags in source.features
                if layer == "transportation" and tags.get("id") == way
            ]
        ).buffer(CONTACT_TOLERANCE_M)
        for way in ids
    }


def _check_buildings(carrier, world):
    def triangles(material):
        vertices, faces = map(np.asarray, world[material])
        return vertices[faces[carrier.faces[material]]]

    road = triangles("road")
    deck = triangles("bridge deck")
    facing = np.cross(deck[:, 1] - deck[:, 0], deck[:, 2] - deck[:, 0])
    soffit = deck[facing[:, 2] < -1e-10]
    for surface, height in ((road, BUILDING_CLEARANCE_M), (soffit, SLAB_DEPTH - 0.004)):
        area = shapely.area(shapely.polygons(surface[:, :, :2]))
        volume = ClearanceCut(surface[area > 1e-10] + [0, 0, 0.002], height)
        for material in ("wall", "roof", "roof tile", "window glazing"):
            if material in world and volume.intersects_surface(*world[material]):
                raise ValueError(f"the fitted deck intersects emitted {material}")


def review(source, world):
    (carrier,) = (
        surface for surface in world.viaduct_surfaces if surface.deck.outline_id == DECK
    )
    deck = carrier.deck
    vertices, faces = map(np.asarray, world["road"])
    raised = indexed_surface_elevations((vertices, faces[carrier.faces["road"]]))
    road = indexed_surface_elevations((vertices, faces))
    edges = tuple(source.transport_graph.connections("motor"))
    ways = _way_geometries(source)
    ports, leads, ground = {}, {}, {}
    for relay in source.transport_graph.road_bridge_relays:
        axis = _line(source, relay.course)
        if deck.footprint.distance(axis.boundary) > 3.0:
            continue
        way = next((number for number, area in ways.items() if area.covers(axis)), None)
        if way is None:
            continue
        name = (
            "exit"
            if way == EXIT
            else "west"
            if axis.centroid.x < deck.origin[0]
            else "east"
        )
        directions = ("motor" in relay.inbound, "motor" in relay.outbound)
        if name in ports or directions != (name != "exit", True):
            raise ValueError(f"unexpected directed access at {name}")
        ports[name] = relay.bridge
        leads[name] = {
            "source_way": way,
            "entry": directions[0],
            "exit": directions[1],
        } | _metrics(axis, road, exclude_ends=True)
        ground[name] = _ground_contact(source, relay, axis, edges, road) | {
            "longitude_latitude": list(geography(relay.terminal.point))
        }
    if set(ports) != {"west", "east", "exit"}:
        raise ValueError(f"missing road connections: {sorted(ports)}")

    def upper(xy):
        return raised(xy, ceiling=deck.height(xy) + PAVEMENT_SEAM_M)

    pairs = {port: _metrics(axis, upper) for port, axis in _paths(source, ports, edges)}
    wanted = {("west", "east"), ("east", "west"), ("west", "exit"), ("east", "exit")}
    if pairs.keys() != wanted:
        raise ValueError(f"unexpected upper connections: {sorted(pairs)}")
    _check_buildings(carrier, world)
    return {
        "approaches": leads,
        "ground_contacts": ground,
        "upper_connections": {f"{a}->{b}": row for (a, b), row in pairs.items()},
        "building_clearance_m": BUILDING_CLEARANCE_M,
    }


def main():
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        item["url"]: item["sha256"]
        for group in catalog["sources"].values()
        for item in group
    }
    snapshot = catalog["source_snapshot"]
    cache = Path("build/reference-sources")
    for centre in (CENTRE, (CENTRE[0] + 0.00007, CENTRE[1] + 0.00009)):
        source, world = _assemble(
            {"at": centre, "radius_m": 280},
            snapshot,
            pins,
            cache,
            automatic_overpasses=True,
        )
        print(json.dumps({"centre": centre} | review(source, world)), flush=True)


if __name__ == "__main__":
    main()
