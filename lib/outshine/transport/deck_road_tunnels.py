"""Fit a mapped service bore from a shared bridge deck to a ground road."""

from collections import defaultdict
from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import (
    face_height,
    surface_overlay,
    triangle_weights,
)
from outshine.terrain.ground_surface import (
    at_grade_width,
    route_area,
    terrain_triangles,
)

from .passage_pavement import MAXIMUM_GRADE, GroundSections
from .rail_parameters import BALLAST_WIDTH
from .rail_tunnels import _context_terrain
from .road_grades import GRADE_LIMITS, carriageway_width
from .road_tunnels import (
    LINING_DEPTH,
    MINIMUM_CLEARANCE,
    PREFERRED_CLEARANCE,
    TerrainTunnel,
    draw_terrain_tunnel,
    fit_floor,
    prepare_tunnel,
    tunnel_surface,
)
from .route_graph import _attributes
from .surface import close_surface

SERVICE_BORE_WIDTH = 3.2
ROAD_SOFFIT_CLEARANCE = 4.8
APPROACH_SLAB_DEPTH = 1.0


@dataclass(frozen=True, slots=True)
class DeckRoadTunnel:
    bore: TerrainTunnel
    parent: int
    deck_cut: shapely.Geometry
    deck_pavement: shapely.Geometry
    elevated_sections: int


def _outgoing(line, point):
    return line if line.coords[0] == point else shapely.reverse(line)


def _outgoing_direction(line, oriented, tags):
    sign = 1 if oriented.coords[0] == line.coords[0] else -1
    return {sign * way for way in _attributes(tags).directions}


def _tunnel_rows(features):
    tunnels, roads = defaultdict(list), defaultdict(list)
    for name, line, tags in features:
        if (
            name != "transportation"
            or tags.get("class") not in GRADE_LIMITS
            or line.geom_type != "LineString"
            or line.length < 0.1
        ):
            continue
        target = tunnels if tags.get("brunnel") == "tunnel" else roads
        if target is roads and at_grade_width(tags) is None:
            continue
        for point in (line.coords[0], line.coords[-1]):
            target[point, tags["class"]].append((line, tags))
    return tunnels, roads


def _follow_tunnel(tunnels, roads, point, kind, allowed, *, first=None):
    coords, accepted = [point], set()
    layer = None
    while True:
        arms = [
            (line, tags) for line, tags in tunnels[point, kind] if line not in accepted
        ]
        if first is not None and not accepted:
            arms = [arm for arm in arms if arm[0] == first]
        if not arms:
            break
        if len(arms) != 1:
            return None
        ((line, tags),) = arms
        oriented = _outgoing(line, point)
        if tags.get("layer", -1) != (
            layer if layer is not None else tags.get("layer", -1)
        ) or allowed != _outgoing_direction(line, oriented, tags):
            return None
        layer = tags.get("layer", -1)
        coords.extend(oriented.coords[1:])
        point = oriented.coords[-1]
        accepted.add(line)
    if len(coords) < 2 or len(roads[point, kind]) != 1:
        return None
    ((line, tags),) = roads[point, kind]
    lead = _outgoing(line, point)
    if allowed != _outgoing_direction(line, lead, tags):
        return None
    route = shapely.LineString(coords)
    if route.is_simple:
        return route, lead, at_grade_width(tags)
    return None


def _slope(height, route, reach):
    stations = route.length - reach, route.length
    xy = shapely.get_coordinates(shapely.line_interpolate_point(route, stations))
    return float(np.diff(height(xy))[0] / reach)


def _minimum_floor(section, supports):
    pavement = section.pavement
    bottom = Mesh(np.c_[pavement.points, pavement.offsets], pavement.triangles)
    for below, area, gap in supports:
        if area.is_empty:
            continue
        points, upper_faces, lower_faces = surface_overlay(bottom, below, area)
        vertices = pavement.triangles[upper_faces]
        weights = triangle_weights(pavement.points[vertices], points)
        limits = face_height(below, lower_faces, points) + gap
        limits -= (pavement.offsets[vertices] * weights).sum(axis=1)
        yield from zip(pavement.sections[vertices], weights, limits, strict=True)


def _maximum_floor(section, deck, above):
    pavement = section.pavement
    xy = pavement.points[pavement.triangles]
    pieces = shapely.intersection(shapely.polygons(xy), deck.footprint)
    points, owners = shapely.get_coordinates(pieces, return_index=True)
    if len(points):
        nodes = pavement.triangles[owners]
        weights = triangle_weights(xy[owners], points)
        limits = above.soffit(points) - PREFERRED_CLEARANCE - 0.15
        limits -= (pavement.offsets[nodes] * weights).sum(axis=1)
        yield from zip(pavement.sections[nodes], weights, limits, strict=True)


def _fit_bore(
    deck,
    above,
    axis,
    lead,
    lane_width,
    protected,
    occupied,
    vertices,
    height,
    roads_below,
    rails_below,
):
    width = max(lane_width, SERVICE_BORE_WIDTH)
    inside = axis.intersection(deck.footprint).length
    if inside >= axis.length - 2 * width:
        return None
    reach = min(
        lead.length - width,
        2 * (PREFERRED_CLEARANCE + LINING_DEPTH) / MAXIMUM_GRADE + 24.0,
    )
    if reach < width:
        return None
    tail = substring(lead, 0, reach)
    context = shapely.LineString([*axis.coords, *tail.coords[1:]]).buffer(2 * width)
    xy, quads, base = _context_terrain(context, vertices, height)
    if not np.isfinite(xy).all():
        return None
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(xy[faces, :2]))
    ground = GroundSections(xy, quads, base, ())
    support_floors = [
        (Mesh(xy, faces), roads_below, ROAD_SOFFIT_CLEARANCE + APPROACH_SLAB_DEPTH)
    ]
    for rail in rails_below:
        floor = Mesh(rail.bore.points.reshape(-1, 3), rail.bore.faces)
        cover = rail.bore.footprint.difference(rail.bore.openings)
        support_floors.append((floor, cover, rail.bore.clearance + LINING_DEPTH))
    first, following = np.asarray(axis.coords)[:2]
    direction = following - first
    direction /= np.linalg.norm(direction)
    grade = float(direction @ deck.surface_gradient(first))
    for fraction in (0.25, 0.5, 0.75, 0.85, 1.0):
        apron = substring(lead, 0, fraction * reach)
        route = shapely.LineString([*axis.coords, *apron.coords[1:]])
        end_grade = _slope(base, route, 2.0)
        if abs(end_grade) > MAXIMUM_GRADE:
            continue
        section = prepare_tunnel(
            route,
            width,
            (inside, axis.length),
            context.envelope,
            protected,
            occupied,
            terrain,
            ground,
            base,
            (xy, faces),
            approach_width=lane_width,
            start_height=deck.height,
        )
        if section is None:
            continue
        prior = section.pavement.prior.copy()
        start, end = np.flatnonzero(section.required)[[0, -1]]
        prior[start : end + 2] -= PREFERRED_CLEARANCE + LINING_DEPTH
        fit = fit_floor(
            replace(section, pavement=replace(section.pavement, prior=prior)),
            (grade, end_grade),
            (xy, faces),
            None,
            (MINIMUM_CLEARANCE, PREFERRED_CLEARANCE),
            floor_minima=tuple(_minimum_floor(section, support_floors)),
            floor_maxima=tuple(_maximum_floor(section, deck, above)),
        )
        if fit is not None and (bore := tunnel_surface(section, *fit[:2])) is not None:
            return bore
    return None


def _deck_clearance(deck, above, bore):
    sections = bore.points
    xy = sections[:, :, :2].reshape(-1, 2)
    under = shapely.intersects_xy(deck.footprint, *xy.T)
    clearance = above.soffit(xy[under]) - sections[:, :, 2].ravel()[under]
    return clearance.min(initial=np.inf) >= bore.clearance + 0.15


def _overpass_prefix(bore, crossing):
    if crossing.is_empty:
        return 0, shapely.Polygon()
    edges = bore.points[:, [0, -1], :2]
    cells = shapely.polygons(np.concatenate((edges[:-1], edges[1:, ::-1]), axis=1))
    touched = np.flatnonzero(shapely.intersects(cells, crossing))
    if not len(touched):
        return 0, shapely.Polygon()
    stop = min(int(touched[-1] + 1), bore.covered[0])
    return stop, shapely.union_all(cells[:stop])


def plan_deck_road_tunnels(
    features,
    decks,
    extent,
    protection,
    obstacles,
    vertices,
    height,
    *,
    roads=(),
    rail_tunnels=(),
):
    decks = tuple(decks)
    parents = [
        deck for deck in decks if deck.stack_spacing == 0 and deck.prescribed_profile
    ]
    if not parents:
        return ()
    tunnels, ground = _tunnel_rows(features)
    if not tunnels:
        return ()
    upper = {deck.footprint: deck for deck in decks if deck.stack_spacing}
    protection = shapely.union_all(protection)
    ground_roads = shapely.union_all(roads)
    occupied = shapely.union_all(obstacles)
    occupied = occupied.union(
        shapely.union_all([rail.bore.openings for rail in rail_tunnels])
    )
    fitted = []
    for deck in parents:
        above = upper.get(deck.footprint)
        if above is None:
            continue
        supports = shapely.union_all([area for _, area in deck.supports or ()])
        tracks = shapely.union_all(
            [route_area(track.axis, BALLAST_WIDTH) for track in deck.tracks]
        )
        reserved = shapely.union_all([supports, tracks, occupied])
        roads_below = ground_roads.intersection(deck.footprint)
        roofs = protection.union(ground_roads.difference(deck.footprint.buffer(2e-6)))
        for name, axis, tags in features:
            if (
                name != "transportation"
                or id(axis) not in deck.carriageways
                or tags.get("motor_vehicle") != "private"
                or axis.geom_type != "LineString"
            ):
                continue
            for point in (axis.coords[0], axis.coords[-1]):
                if not extent.covers(shapely.Point(point)):
                    continue
                arm = _outgoing(axis, point)
                previous = shapely.reverse(arm)
                directions = _outgoing_direction(axis, previous, tags)
                if len(directions) != 1 or not tunnels[point, tags["class"]]:
                    continue
                course = _follow_tunnel(
                    tunnels, ground, point, tags["class"], directions
                )
                if course is None:
                    continue
                route, lead, receiving_width = course
                width = carriageway_width(tags)
                if receiving_width is None or receiving_width + 0.15 < width:
                    continue
                protected = roofs.difference(
                    route_area(lead, receiving_width).buffer(2e-6)
                )
                bore = _fit_bore(
                    deck,
                    above,
                    route,
                    lead,
                    width,
                    protected,
                    reserved,
                    vertices,
                    height,
                    roads_below,
                    rail_tunnels,
                )
                if bore is None or not _deck_clearance(deck, above, bore):
                    continue
                stop, raised = _overpass_prefix(bore, roads_below)
                if stop:
                    bore = replace(bore, openings=bore.openings.difference(raised))
                local_cut = bore.footprint.intersection(deck.footprint)
                approach = shapely.LineString([*previous.coords[-2:], route.coords[1]])
                fill = route_area(approach, width).intersection(deck.footprint)
                fitted.append(DeckRoadTunnel(bore, id(deck), local_cut, fill, stop))
                occupied = occupied.union(bore.footprint)
                reserved = reserved.union(bore.footprint)
    return tuple(fitted)


def draw_deck_road_tunnel(meshes, tunnel, height, extent):
    def add(material, vertices, faces):
        local, selected = crop_triangles(vertices, np.asarray(faces), extent.bounds)
        if len(selected):
            meshes.add(material, local, selected)

    bore, stop = tunnel.bore, tunnel.elevated_sections
    if stop:
        width = bore.points.shape[1]
        seam = stop * width
        first, last = bore.covered
        before = bore.faces.min(axis=1) < seam
        floor = Mesh(bore.points[: stop + 1].reshape(-1, 3), bore.faces[before, ::-1])
        slab = close_surface(floor, APPROACH_SLAB_DEPTH)
        cap = len(floor.triangles)
        add("road", slab.vertices, slab.triangles[:cap])
        add("bridge deck", slab.vertices, slab.triangles[cap:])
        bore = replace(
            bore,
            points=bore.points[stop:],
            faces=bore.faces[~before] - seam,
            covered=(first - stop, last - stop),
        )
    draw_terrain_tunnel(SimpleNamespace(add=add), bore, height)
