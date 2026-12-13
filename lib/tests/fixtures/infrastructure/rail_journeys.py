"""Drive each fitted branch of a pinned turnout or level crossing."""

from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.rail_itineraries import _tracks, route_street_tram
from outshine.architecture.transport.rail_network import route_ground_rail
from outshine.architecture.transport.tram_rails import (
    RAIL_HEAD_SPACING_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world import ground_contacts
from outshine.world.road_terrain import metres_at

from .rail_vehicle import body_clearance


def _ports(case):
    stops = []
    for mode, first, last, *_ in case["links"]:
        if mode == "rail":
            ends = (np.array([first, last]) - case["at"])[:, ::-1] * metres_at(
                case["at"][0]
            )
            stops.append(max(ends, key=np.linalg.norm))
    if case["family"] == "turnout" and len(stops) == 3:
        facing = np.array(stops) @ np.array(stops).T
        stem = np.flatnonzero((facing < 0).sum(axis=1) == 2)
        if len(stem) != 1:
            raise ValueError("ambiguous turnout approach")
        stops.insert(0, stops.pop(stem.item()))
    elif case["family"] != "crossing" or len(stops) != 2:
        raise ValueError("expected a three-arm turnout or two-arm crossing")
    return shapely.points(stops)


def _fit(stops, axes):
    if not axes:
        raise ValueError("no fitted tracks")
    for stop in stops:
        axis = min(axes, key=stop.distance)
        yield axis.interpolate(axis.project(stop)).coords[0]


def distinct_exits(a, b):
    return all(
        shapely.Point(path.coords[-1]).distance(other) > RAIL_HEAD_WIDTH_M
        for path, other in ((a, b), (b, a))
    )


def _unsupported(height, path):
    missing = 0
    for side in (-1, 1):
        head = path.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
        if head.is_empty or head.geom_type != "LineString":
            raise ValueError("broken wheel trajectory")
        samples = head.interpolate(np.arange(0.005, head.length, 0.01))
        missing += np.count_nonzero(
            ~np.isfinite(height(shapely.get_coordinates(samples)))
        )
    return int(missing)


def _drive(assemble, stops, exit_index, tram):
    paths = []

    def select(axes, route):
        points = list(_fit(stops, axes))
        ends = points[0], points[exit_index]
        forward = route(ends)
        if not forward[0].equals_exact(route(ends[::-1])[0].reverse(), 1e-5):
            raise ValueError("return route differs")
        paths.append(forward[0])
        return ends, forward

    def ground(beds, tunnels, crossings, spans, journey):
        fixed = tuple(spans)
        axes = [axis for _, axis, _ in _tracks(beds)]
        axes.extend(track.axis for crossing in crossings for track in crossing.tracks())
        return select(
            axes, lambda ends: route_ground_rail(beds, tunnels, crossings, fixed, ends)
        )[1]

    def plan(source, decks):
        if tram:
            layout = source.street_tram_formation
            source.street_tram_route = select(
                layout.axes, lambda ends: route_street_tram(layout, *ends)
            )[0]
        else:
            source.rail_route = (stops[0].coords[0], stops[exit_index].coords[0])
        return ()

    with patch.object(ground_contacts, "route_ground_rail", ground):
        _, mesh = assemble(planned_connections=plan)
    if len(paths) != 1:
        raise ValueError("journey was not assembled once")
    path = paths[0]
    heads = indexed_surface_elevations(mesh["rail head"])
    missing = _unsupported(heads, path)
    poses, collisions = (0, []) if missing else body_clearance(mesh, path, tram, heads)
    return path, missing, poses, collisions


def review(case, assemble):
    stops = _ports(case)
    tram = any(tags.get("subclass") == "tram" for *_, tags in case["evidence"])
    paths = []
    trips = []
    for index in range(1, len(stops)):
        path, missing, poses, collisions = _drive(assemble, stops, index, tram)
        paths.append(path)
        trips.append(
            {
                "length_m": round(path.length, 2),
                "unsupported_samples": missing,
                "body_poses": poses,
                "body_intersections": collisions,
                "exit_shift_m": round(
                    stops[index].distance(shapely.Point(path.coords[-1])), 3
                ),
            }
        )
    result = {"trips": trips}
    if len(paths) == 2 and not distinct_exits(*paths):
        result["error"] = "turnout exits share one track"
    elif any(trip["unsupported_samples"] for trip in trips):
        result["error"] = "missing rail head support"
    elif any(trip["body_intersections"] for trip in trips):
        result["error"] = "vehicle body intersects scene"
    return result
