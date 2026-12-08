"""Assemble selected original-OSM corridors and their escalator contact."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.buildings.escalators import draw_escalator
from outshine.architecture.buildings.indoor_stairs import (
    IndoorEscalator,
    corridor_level,
)
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.bridges import cap_mesh, slab
from outshine.architecture.transport.road_tunnels import wall_panels
from outshine.geometry.clearance_cut import ClearanceCut

SHAFT_SIDE_M = 0.22
SLAB_DEPTH_M = 0.24


@dataclass(frozen=True, slots=True)
class Corridor:
    path: shapely.LineString
    footprint: shapely.Polygon
    ports: tuple[shapely.LineString, shapely.LineString]
    height: float


@dataclass(frozen=True, slots=True)
class IndoorRoute:
    approach: Corridor
    transfer: IndoorEscalator
    exit: Corridor
    shaft: np.ndarray
    headroom: float


def _way_chain(ways, start, end, level):
    nodes = []
    current = start
    for index, (way, target) in enumerate(ways):
        tags = way["tags"]
        ids = way["nodes"]
        if (
            corridor_level(tags) != level
            or ids.count(current) != 1
            or ids.count(target) != 1
        ):
            return ()
        a, b = ids.index(current), ids.index(target)
        if a == b:
            return ()
        direction = tags.get("oneway:foot")
        if (direction == "yes" and a > b) or (direction == "-1" and a < b):
            return ()
        part = ids[min(a, b) : max(a, b) + 1]
        nodes.extend((part if a < b else part[::-1])[int(index > 0) :])
        current = target
    return nodes if current == end else ()


def fit_corridor(points, width, height, edge, *, departure):
    path = shapely.LineString(points)
    layout = route_sections(path, width, spread_miters=True)
    if layout is None:
        return None
    _, sections, _, _ = layout
    index = 0 if departure else -1
    along = sections[index, 0] - sections[index, 1]
    sections[index] = edge if along @ (edge[0] - edge[1]) > 0 else edge[::-1]
    cells = shapely.polygons(
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
    )
    if not shapely.is_valid(cells).all():
        return None
    footprint = shapely.union_all(cells, grid_size=1e-6)
    if (
        not isinstance(footprint, shapely.Polygon)
        or footprint.area + 1e-5 < shapely.area(cells).sum()
    ):
        return None
    ports = tuple(shapely.LineString(section) for section in sections[[0, -1]])
    return Corridor(path, footprint, ports, height)


def fit_indoor_route(nodes, itinerary, transfer, project, *, width=1.8, headroom=2.5):
    """Fit a directed route with one indoor transfer and exact source-node joins.

    Itinerary rows contain an original way and its start and end contact nodes.
    Candidate heights come from the already fitted escalator landings.
    """
    itinerary = tuple(itinerary)
    if not np.isfinite([width, headroom]).all() or min(width, headroom) <= 0:
        return None
    crossings = [
        i
        for i, (way, _, _) in enumerate(itinerary)
        if way["tags"].get("highway") == "steps"
    ]
    if len(crossings) != 1 or not 0 < crossings[0] < len(itinerary) - 1:
        return None
    index = crossings[0]
    way, start, end = itinerary[index]
    if any(a[2] != b[1] for a, b in pairwise(itinerary)):
        return None
    if {start, end} != {transfer.start[0], transfer.end[0]}:
        return None
    forward = start == transfer.start[0]
    if transfer.conveying not in {"reversible", "forward" if forward else "backward"}:
        return None
    if tuple(way["nodes"]) != (transfer.start[0], transfer.end[0]):
        return None
    start_level, end_level = (transfer.start[1], transfer.end[1])[
        :: 1 if forward else -1
    ]
    approach = _way_chain(
        [(item, b) for item, _, b in itinerary[:index]],
        itinerary[0][1],
        start,
        start_level,
    )
    exit = _way_chain(
        [(item, b) for item, _, b in itinerary[index + 1 :]],
        end,
        itinerary[-1][2],
        end_level,
    )
    if (
        not approach
        or not exit
        or any(node not in nodes for node in (*approach, *exit))
    ):
        return None
    approach_points = project(*np.array([nodes[node] for node in approach]).T)
    exit_points = project(*np.array([nodes[node] for node in exit]).T)
    flight = transfer.flight
    section = flight.sections
    across = section[:, 1] - section[:, 0]
    across *= (SHAFT_SIDE_M / np.linalg.norm(across, axis=1))[:, None]
    shaft = np.round(section + np.stack((-across, across), axis=1), 6)
    ends = shaft[[0, -1]][:: 1 if forward else -1]
    heights = [port.elevation for port in flight.ports][:: 1 if forward else -1]
    before = fit_corridor(approach_points, width, heights[0], ends[0], departure=False)
    after = fit_corridor(exit_points, width, heights[1], ends[1], departure=True)
    if before is None or after is None:
        return None
    shaft_plan = shapely.Polygon(np.r_[shaft[:, 0], shaft[::-1, 1]])
    if any(
        shaft_plan.intersection(part.footprint).area > 1e-5 for part in (before, after)
    ):
        return None
    if (
        abs(before.height - after.height) < headroom + 2 * SLAB_DEPTH_M
        and before.footprint.intersection(after.footprint).area > 1e-5
    ):
        return None
    return IndoorRoute(before, transfer, after, shaft, headroom)


def _draw_corridor(meshes, corridor, headroom):
    floor = corridor.height
    slab(
        meshes,
        "paving",
        corridor.footprint,
        lambda xy: np.full(len(xy), floor),
        SLAB_DEPTH_M,
    )
    slab(
        meshes,
        "bridge deck",
        corridor.footprint,
        lambda xy: np.full(len(xy), floor + headroom + SLAB_DEPTH_M),
        SLAB_DEPTH_M,
    )
    wall = corridor.footprint.boundary.difference(
        shapely.union_all(corridor.ports), grid_size=1e-6
    )
    for path in shapely.get_parts(wall):
        if path.geom_type != "LineString":
            continue
        xy = shapely.get_coordinates(path)
        panels = np.stack((xy[:-1], xy[1:]), axis=1)
        bottom = np.dstack((panels, np.full(panels.shape[:2], floor)))
        wall_panels(meshes, bottom, bottom + [0, 0, headroom])


def shaft_ceiling(flight, headroom):
    z = flight.heights
    return np.r_[z[0], np.maximum(z[:-1], z[1:]), z[-1]] + headroom


def draw_shaft_lining(meshes, flight, xy, headroom, *, wall="retaining wall"):
    z = flight.heights
    lower = np.r_[z[0], np.minimum(z[:-1], z[1:]), z[-1]]
    bottom = np.dstack((xy, np.repeat(lower[:, None], 2, axis=1)))
    ceiling = np.dstack(
        (xy, np.repeat(shaft_ceiling(flight, headroom)[:, None], 2, axis=1))
    )
    for side in (0, 1):
        wall_panels(
            meshes,
            np.stack((bottom[:-1, side], bottom[1:, side]), axis=1),
            np.stack((ceiling[:-1, side], ceiling[1:, side]), axis=1),
            reverse=side == 0,
            material=wall,
        )
        if np.array_equal(xy[:, side], flight.sections[:, side]):
            continue
        panel = np.stack(
            (
                xy[:-1, side],
                flight.sections[:-1, side],
                flight.sections[1:, side],
                xy[1:, side],
            ),
            axis=1,
        )
        bed = np.dstack((panel, np.repeat(z[:, None], 4, axis=1)))
        faces = 4 * np.arange(len(z))[:, None] + [0, 1, 2, 0, 2, 3]
        faces = faces.reshape(-1, 3)
        meshes.add("bridge deck", bed.reshape(-1, 3), faces if side else faces[:, ::-1])
    faces = 2 * np.arange(len(z))[:, None] + [0, 1, 3, 0, 3, 2]
    meshes.add("bridge deck", ceiling.reshape(-1, 3), faces.reshape(-1, 3))


def draw_indoor_route(meshes, route):
    _draw_corridor(meshes, route.approach, route.headroom)
    draw_shaft_lining(meshes, route.transfer.flight, route.shaft, route.headroom)
    draw_escalator(meshes, route.transfer.flight)
    _draw_corridor(meshes, route.exit, route.headroom)


def indoor_clearance(route, entrance):
    corridors = [route.approach, route.exit]
    floors = [
        vertices[faces]
        for area, elevation in [
            *((c.footprint, c.height) for c in corridors),
            (entrance, route.exit.height),
        ]
        for vertices, faces in (
            cap_mesh(area, lambda xy, z=elevation: np.full(len(xy), z)),
        )
    ]
    z = route.transfer.flight.heights
    xy = np.concatenate((route.shaft[:-1], route.shaft[1:, ::-1]), axis=1)
    shaft = np.dstack((xy, np.broadcast_to(z[:, None], xy.shape[:2])))
    floors.append(shaft[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3, 3))
    lower = np.concatenate(floors)
    lower[:, :, 2] -= SLAB_DEPTH_M
    return ClearanceCut(lower, route.headroom + 2 * SLAB_DEPTH_M)
