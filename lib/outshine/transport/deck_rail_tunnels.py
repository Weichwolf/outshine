"""Fit a mapped rail bore from an emitted bridge deck to a buried continuation."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import terrain_triangles

from .passage_pavement import GroundSections
from .rail_approaches import MAXIMUM_GRADE_CHANGE
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M as CONTACT_TOLERANCE_M
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, MAXIMUM_RAIL_GRADE
from .rail_routes import trace_rail_chains
from .rail_tunnels import (
    AREA_TOLERANCE_M2,
    RAIL_APPROACH_REACH_M,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
    RailTunnel,
    _context_terrain,
    _deck_aligned_approach,
    _track_hardware,
)
from .road_tunnels import LINING_DEPTH, fit_floor, prepare_tunnel, tunnel_surface
from .route_tiles import geography
from .viaduct_tracks import _track_parts

DECK_TUNNEL_REACH_M = RAIL_APPROACH_REACH_M + 8 * RAIL_BORE_WIDTH_M


def _direct_tunnel_axes(graph, project):
    joins = {joint.tunnel: joint for joint in graph.rail_tunnel_joints}
    surfaced = {portal.structure for portal in graph.portals}
    paths = [path for path in graph.paths if path.attributes.domain[2] == "tunnel"]
    for nodes in trace_rail_chains(path.nodes for path in paths):
        left, right = nodes[0], nodes[-1]
        if right in joins:
            nodes, left, right = nodes[::-1], right, left
        if left not in joins or right in joins or right in surfaced:
            continue
        join = joins[left]
        if nodes[1].point != join.tunnel_next:
            continue
        points = project(*np.asarray([geography(node.point) for node in nodes]).T)
        line = shapely.LineString(points)
        if line.is_simple and line.length >= 4 * RAIL_BORE_WIDTH_M:
            yield join, line


def _direct_deck_port(join, line, decks, extent, project):
    expected = project(*np.asarray([geography(join.bridge_next)]).T)[0]
    mapped = np.asarray(line.coords[0])
    observed = expected - mapped
    observed /= np.linalg.norm(observed)
    contacts = []
    for deck in decks:
        if deck.outline_layer != join.bridge.domain[1]:
            continue
        occupied = shapely.union_all(
            [deck.lane_space, *(area for _, area in deck.walks)]
        )
        for track in deck.tracks:
            xy = np.asarray(track.axis.coords)
            for endpoint, neighbour in ((0, 1), (-1, -2)):
                point = xy[endpoint]
                if np.linalg.norm(point - mapped) > BALLAST_WIDTH / 8:
                    continue
                inward = xy[neighbour] - point
                inward /= np.linalg.norm(inward)
                if (
                    np.linalg.norm(inward - observed) * BALLAST_WIDTH
                    > CONTACT_TOLERANCE_M
                ):
                    continue
                for bed, hardware in _track_parts(track, deck, extent, occupied):
                    if not bed.dwithin(shapely.Point(point), CONTACT_TOLERANCE_M):
                        continue
                    normal = hardware.plane_frame[:, 2]
                    origin = hardware.plane_origin
                    gradient = -normal[:2] / normal[2]
                    elevation = float(origin[2] + (point - origin[:2]) @ gradient)
                    if (
                        abs(elevation - deck.height(point) - BALLAST_DEPTH)
                        > CONTACT_TOLERANCE_M
                    ):
                        continue
                    contacts.append(
                        (
                            track.recipe,
                            point,
                            -inward,
                            elevation,
                            float(-inward @ gradient),
                        )
                    )
    return contacts[0] if len(contacts) == 1 else None


def _deck_bore_layout(axis, point, tangent):
    mapped = np.asarray(axis.coords)
    mapped[0] = point
    route = substring(shapely.LineString(mapped), 0, DECK_TUNNEL_REACH_M)
    smoothed = _deck_aligned_approach(shapely.reverse(route), -tangent)
    return None if smoothed is None else shapely.reverse(smoothed)


def _fit_deck_bore(route, recipe, port, protected, occupied, vertices, outside_height):
    width = RAIL_BORE_WIDTH_M
    corridor = route.buffer(width, cap_style="square", join_style="mitre")
    ground, quads, height = _context_terrain(corridor, vertices, outside_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(ground[faces, :2]))
    section = prepare_tunnel(
        route,
        width,
        (2 * width, route.length),
        corridor.envelope,
        protected,
        occupied,
        terrain,
        GroundSections(ground, quads, height, ()),
        height,
        (ground, faces),
        rail_floor=True,
        approach_width=BALLAST_WIDTH,
        buried_end=True,
    )
    if section is None:
        return None
    prior = section.pavement.prior.copy()
    prior[section.required.nonzero()[0][0] :] -= RAIL_BORE_CLEARANCE_M + LINING_DEPTH
    prior[0], grade = port
    section = replace(section, pavement=replace(section.pavement, prior=prior))
    fit = fit_floor(
        section,
        (grade, None),
        (ground, faces),
        None,
        (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
        grade=MAXIMUM_RAIL_GRADE,
        grade_change=MAXIMUM_GRADE_CHANGE,
    )
    bore = tunnel_surface(section, *fit[:2]) if fit is not None else None
    if bore is None or bore.openings.intersection(protected).area > AREA_TOLERANCE_M2:
        return None
    hardware = _track_hardware(bore, recipe)
    return (
        None
        if hardware is None
        else RailTunnel(replace(bore, buried_end=True), hardware, frozenset())
    )


def plan_deck_tunnels(
    graph, project, decks, extent, protected, occupied, vertices, height
):
    protected = shapely.union_all(protected)
    occupied = shapely.union_all(occupied)
    for join, axis in _direct_tunnel_axes(graph, project):
        if not extent.covers(shapely.Point(axis.coords[0])):
            continue
        port = _direct_deck_port(join, axis, decks, extent, project)
        if port is None:
            continue
        recipe, point, tangent, elevation, grade = port
        route = _deck_bore_layout(axis, point, tangent)
        if route is None:
            continue
        tunnel = _fit_deck_bore(
            route, recipe, (elevation, grade), protected, occupied, vertices, height
        )
        if tunnel is None:
            continue
        occupied = occupied.union(tunnel.bore.footprint)
        bore = tunnel.bore
        yield replace(
            tunnel,
            bore=replace(
                bore,
                openings=bore.openings.intersection(extent),
                footprint=bore.footprint.intersection(extent),
            ),
            clip_bounds=extent.bounds,
        )
