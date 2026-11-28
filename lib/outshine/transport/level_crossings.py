"""Join evidenced single-track level crossings to the paved ground."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import (
    carriageway_footprint,
    clip_route_areas,
    terrain_triangles,
)

from .elevated_rail import BALLAST_WIDTH
from .rail_crossing_surface import RAIL_RISE_M, TRACK_LIFT_M, fit_crossing_surface
from .rail_hardware import RailRecipe
from .rail_hardware._geometry import SECTION
from .rail_switch_hardware import drape_section, sleeper_footprints
from .route_tiles import geography
from .tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_WIDTH_M,
    track_strips,
)

PREFERRED_HALF_BED_M = 2.6
CONTACT_REACH_M = 15.0
RESERVATION_GAP_M = 0.05
GRID_M = 1e-6
RECIPE = RailRecipe()


@dataclass(frozen=True, slots=True)
class LevelCrossing:
    footprint: shapely.Polygon
    products: tuple


def _pavement_direction(graph, node, project):
    neighbours = set()
    for path in graph.paths:
        for i, vertex in enumerate(path.nodes):
            if vertex == node:
                neighbours.update(
                    entry.point
                    for entry in path.nodes[max(0, i - 1) : i + 2]
                    if entry != node
                )
    if len(neighbours) != 2:
        return None
    xy = project(*np.asarray([geography(point) for point in sorted(neighbours)]).T)
    direction = xy[1] - xy[0]
    length = np.linalg.norm(direction)
    return direction / length if length > 1e-6 else None


def _strips(line, offset, width, domain):
    return shapely.union_all(
        track_strips((line,), offset, width), grid_size=GRID_M
    ).intersection(domain, grid_size=GRID_M)


def _meshes(surface, outline, line, roads):
    roads = {name: clip_route_areas((mask,), outline) for name, mask in roads.items()}
    paving = shapely.union_all(list(roads.values()), grid_size=GRID_M)
    track = outline.difference(paving, grid_size=GRID_M)
    shoulder_width = 2 * TRACK_LIFT_M
    shoulders = clip_route_areas((track,), paving.buffer(shoulder_width))
    ballast = track.difference(shoulders, grid_size=GRID_M)

    def shoulder_top(xy):
        distance = shapely.distance(shapely.points(xy), paving)
        weight = np.clip(distance / shoulder_width, 0, 1)
        return -FLANGEWAY_DEPTH_M - (RAIL_RISE_M - FLANGEWAY_DEPTH_M) * weight

    running = (RECIPE.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    flange = (RECIPE.gauge_m - FLANGEWAY_WIDTH_M) / 2
    heads = _strips(line, running, RAIL_HEAD_WIDTH_M, outline)
    grooves = _strips(line, flange, FLANGEWAY_WIDTH_M, paving)
    heads = heads.difference(grooves.buffer(4 * GRID_M), grid_size=GRID_M)
    ramp = SECTION[5, 1] - SECTION[6, 1]
    web = _strips(line, running, 2 * SECTION[3, 0], track)
    foot = _strips(line, running, SECTION[1, 0] - SECTION[0, 0], track)
    sleepers = sleeper_footprints((line,), outline, RECIPE).intersection(
        track, grid_size=GRID_M
    )
    panels = paving.difference(shapely.union_all([heads, grooves]), grid_size=GRID_M)
    sections = [
        ("rail ballast", ballast, -TRACK_LIFT_M, -RAIL_RISE_M),
        ("rail ballast", shoulders, -TRACK_LIFT_M, shoulder_top),
        ("rail sleeper", sleepers, -RAIL_RISE_M, -SECTION[6, 1]),
        ("rail head", foot, -SECTION[6, 1], SECTION[2, 1] - SECTION[6, 1]),
        ("rail head", web, SECTION[2, 1] - SECTION[6, 1], ramp),
        ("rail head", heads, ramp, 0.0),
        ("tram flangeway", grooves, -RAIL_RISE_M, -FLANGEWAY_DEPTH_M),
        *(
            (name, clip_route_areas((mask,), panels), -RAIL_RISE_M, 0.0)
            for name, mask in roads.items()
        ),
    ]
    triangles = surface.vertices[surface.triangles]
    index = shapely.STRtree(shapely.polygons(triangles[:, :, :2]))
    return tuple(
        (name, *drape_section(triangles, index, domain, low, high))
        for name, domain, low, high in sections
        if not domain.is_empty and domain.area > 1e-9
    )


def _crossing_pavement(roads, paving, outline):
    local = clip_route_areas((paving,), outline)
    joined = local.buffer(TRACK_LIFT_M).buffer(-TRACK_LIFT_M)
    infill = clip_route_areas((joined.difference(local, grid_size=GRID_M),), outline)
    if infill.is_empty:
        return roads, local
    panels = dict(roads)
    panels["paving"] = panels["paving"].union(infill, grid_size=GRID_M)
    return panels, local.union(infill, grid_size=GRID_M)


def _track_approaches(line, contact, extent, reserved):
    station = line.project(contact)
    if min(station, line.length - station) < CONTACT_REACH_M:
        return None
    approach = substring(line, station - CONTACT_REACH_M, station + CONTACT_REACH_M)
    clearances = [extent.boundary.distance(approach)]
    if not reserved.is_empty:
        clearances.append(reserved.distance(approach))
    half_width = min(PREFERRED_HALF_BED_M, min(clearances) - RESERVATION_GAP_M - GRID_M)
    if half_width < BALLAST_WIDTH / 2:
        return None
    allowance = half_width + RESERVATION_GAP_M
    zone = extent.buffer(-allowance).difference(reserved.buffer(allowance))
    path = next(
        (
            segment
            for segment in shapely.get_parts(line.intersection(zone))
            if segment.geom_type == "LineString" and segment.distance(contact) < GRID_M
        ),
        None,
    )
    if path is None:
        return None
    joined = path.project(contact)
    if min(joined, path.length - joined) < CONTACT_REACH_M - GRID_M:
        return None
    outline = path.buffer(half_width, cap_style="flat", join_style="mitre")
    if outline.geom_type != "Polygon" or outline.intersection(reserved).area > 1e-6:
        return None
    return path, outline, half_width


def plan_level_crossings(
    graph, project, courses, extent, roads, blocked, vertices, quads
):
    contacts = [item for item in graph.contacts if item.rail.domain[0] == "rail"]
    if not contacts or not courses:
        return ()
    by_node = defaultdict(list)
    relevant = {item.rail for item in contacts}
    for nodes, line in courses:
        for node in relevant.intersection(nodes):
            by_node[node].append(line)
    carriageways = carriageway_footprint(roads)
    paving = shapely.union_all(list(roads.values()), grid_size=GRID_M)
    fixed = shapely.union_all(blocked)
    local = extent.buffer(-BALLAST_WIDTH / 2 - RESERVATION_GAP_M)
    terrain = None
    placed = []
    for item in contacts:
        arms = by_node[item.rail]
        xy = project(*np.asarray([geography(item.rail.point)]).T)[0]
        contact = shapely.Point(xy)
        if (
            len(arms) != 1
            or not local.covers(contact)
            or not carriageways.covers(contact)
        ):
            continue
        direction = _pavement_direction(graph, item.road, project)
        if direction is None:
            continue
        permitted = contact.buffer(CONTACT_REACH_M)
        reserved = fixed.union(paving.difference(permitted))
        track = _track_approaches(arms[0], contact, extent, reserved)
        if track is None:
            continue
        path, outline, half_width = track
        if terrain is None:
            terrain = shapely.STRtree(
                shapely.polygons(vertices[terrain_triangles(quads), :2])
            )
        panels, contact_pavement = _crossing_pavement(roads, paving, outline)
        surface = fit_crossing_surface(
            path, outline, contact_pavement, direction, vertices, terrain, half_width
        )
        if surface is not None:
            placed.append(
                LevelCrossing(outline, _meshes(surface, outline, path, panels))
            )
            fixed = fixed.union(outline)
    return tuple(placed)
