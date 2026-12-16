"""Fit dry lower routes and the height of the decks that cover them."""

from dataclasses import dataclass, replace
from itertools import chain, pairwise

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import coo_matrix
from shapely.ops import substring

from outshine.architecture.transport.bridge_junctions import (
    BANK_SHOULDER_M,
    bank_walk_openings,
    bridge_bank_fitter,
    bridge_routes,
    clip_bank_junctions,
    connected_bridge_crossings,
    crossing_features,
    crossing_routes,
    deck_bank_contacts,
)
from outshine.architecture.transport.passage_pavement import (
    MAXIMUM_GRADE,
    PROFILE_REACH_M,
    GroundSections,
    profile_triangles,
    profile_vertices,
    sample_profile,
    triangle_weights,
)
from outshine.architecture.transport.pedestrian_tunnel_routes import walk_tunnel_routes
from outshine.architecture.transport.road_grade_contacts import GRADE_CHANGE_PER_M
from outshine.architecture.transport.route_tiles import geography
from outshine.architecture.transport.stepped_bridge import fit_stepped_bridge
from outshine.architecture.transport.water_span import DECK_PROFILE_ERROR_M
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    at_grade_width,
    path_material,
    path_width,
    route_area,
)

CLEARANCE_M = 2.60
FLOOR_ABOVE_WATER_M = 0.25
UNDERSIDE_ABOVE_WATER_M = 0.05
INFERRED_ROAD_FREEBOARD_M = 0.6
PROFILE_SPACING_M = 1.75


@dataclass(frozen=True)
class StairContact:
    end: int | None
    sections: np.ndarray
    elevation: float | None
    opening: shapely.Geometry


@dataclass(frozen=True)
class PassageRoute:
    line: shapely.Geometry
    station: np.ndarray
    sections: np.ndarray
    footprint: shapely.Geometry
    ceilings: tuple
    floor: np.ndarray
    material: str
    stair_contacts: tuple[StairContact, ...]
    layer: int = 0
    mapped_tunnel: bool = False
    clearance_floors: tuple[tuple[Mesh, shapely.Geometry, float], ...] = ()
    clearance_ceilings: tuple[tuple[Mesh, shapely.Geometry, float], ...] = ()
    level_intervals: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class Passage:
    route: PassageRoute
    surface: SurfaceSampler
    breaks: np.ndarray
    joined_edge: shapely.Geometry | None = None
    side_openings: tuple[shapely.Geometry, ...] = ()

    @property
    def footprint(self):
        return self.route.footprint

    @property
    def retaining_edge(self):
        boundary = self.footprint.boundary
        openings = self.side_openings
        if self.joined_edge is not None:
            openings += (self.joined_edge,)
        return (
            boundary.difference(shapely.union_all(openings).buffer(2e-6))
            if openings
            else boundary
        )

    def heights(self, ground):
        z = self.surface.partition_heights(ground[:, :2])
        if not np.isfinite(z).all():
            raise ValueError("Lower crossing must have a complete floor")
        return z


def transverse_contacts(line, crossings, water, *, minimum_approach=4):
    for i, crossing in enumerate(crossings):
        span = crossing.span
        for part in shapely.get_parts(line.intersection(crossing.footprint)):
            if (
                part.geom_type != "LineString"
                or part.length < 2
                or part.intersects(water)
            ):
                continue
            ends = np.asarray(part.coords)[[0, -1]]
            along = abs((ends[1] - ends[0]) @ span.direction)
            side = (ends - span.origin) @ (span.direction[[1, 0]] * [1, -1])
            if along > part.length / 2 or side.prod() >= 0:
                continue
            a, b = np.sort(shapely.line_locate_point(line, shapely.points(ends)))
            if a >= minimum_approach and line.length - b >= minimum_approach:
                yield i, a, b


def route_sections(
    line,
    width,
    *,
    keep_knots=True,
    spread_miters=False,
    width_profile=None,
    linear_edges=(),
    fixed_stations=(),
    maximum_step_m=PROFILE_SPACING_M,
):
    source_edges = np.diff(np.asarray(line.coords), axis=0)
    source_lengths = np.linalg.norm(source_edges, axis=1)
    knots = np.r_[0, source_lengths.cumsum()]
    regular = np.linspace(0, knots[-1], 1 + int(np.ceil(knots[-1] / maximum_step_m)))[
        1:-1
    ]
    if keep_knots:
        fixed = np.union1d(knots, fixed_stations) if fixed_stations else knots
        slot = np.searchsorted(knots, regular)
        inside = np.searchsorted(fixed, regular)
        nearest = np.minimum(regular - fixed[inside - 1], fixed[inside] - regular)
        keep = nearest > 0.025
        if linear_edges:
            keep &= ~np.isin(slot - 1, linear_edges)
        if spread_miters and (source_lengths > 0).all():
            direction = source_edges / source_lengths[:, None]
            turn = np.clip((direction[:-1] * direction[1:]).sum(axis=1), -0.999, 1)
            reach = np.r_[0, 0.5 * width * np.sqrt((1 - turn) / (1 + turn)), 0]
            keep &= (regular - knots[slot - 1]) > reach[slot - 1]
            keep &= (knots[slot] - regular) > reach[slot]
        station = np.sort(np.r_[fixed, regular[keep]])
    else:
        fixed = np.r_[0, fixed_stations, knots[-1]]
        if fixed_stations:
            regular = regular[np.min(abs(regular[:, None] - fixed), axis=1) > 0.025]
        station = np.sort(np.r_[fixed, regular])
    xy = shapely.get_coordinates(shapely.line_interpolate_point(line, station))
    delta = np.diff(xy, axis=0)
    distances = np.linalg.norm(delta, axis=1)
    if not len(distances) or distances.min() < 0.01:
        return None
    direction = delta / distances[:, None]
    lateral = direction[:, [1, 0]] * [1, -1]
    cosine = 1 + (direction[1:] * direction[:-1]).sum(axis=1)
    if np.any(cosine < 0.5):
        return None
    side = np.vstack(
        (lateral[0], (lateral[:-1] + lateral[1:]) / cosine[:, None], lateral[-1])
    )
    span = width
    if width_profile is not None:
        span = np.interp(station, *width_profile)[:, None, None]
    sections = np.round(
        xy[:, None, :]
        + (span / 2) * np.array([1, -1])[None, :, None] * side[:, None, :],
        6,
    )
    corners = profile_vertices(sections).reshape(-1, 2)[
        profile_triangles(len(sections))
    ]
    a, b = (corners[:, 1:] - corners[:, :1]).transpose(1, 0, 2)
    if np.any(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0] >= -1e-8):
        return None
    cells = shapely.polygons(
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
    )
    if not shapely.is_valid(cells).all():
        return None
    footprint = shapely.union_all(cells, grid_size=1e-6)
    if (
        footprint.geom_type != "Polygon"
        or footprint.area + 1e-5 < shapely.area(cells).sum()
    ):
        return None
    return station, sections, cells, footprint


def clear_approach_tails(line, width, occupied, crossings, water, contacts):
    if occupied.is_empty or line.distance(occupied) > width:
        return line
    required = {i for i, _, _ in contacts}
    available = line.difference(occupied.buffer(width / 2 + 0.05))
    return max(
        (
            part
            for part in shapely.get_parts(available)
            if part.geom_type == "LineString"
            and {i for i, _, _ in transverse_contacts(part, crossings, water)}
            == required
        ),
        key=lambda part: part.length,
        default=None,
    )


def stair_contacts(line, cells, footprint, stairs):
    contacts = []
    ends = shapely.get_point(line, [0, -1])
    for stair in stairs:
        touched = stair.footprint.intersection(footprint)
        if touched.area <= 1e-5:
            continue
        for tread, port in zip(stair.treads[[0, -1]], stair.ports, strict=True):
            nearby = shapely.dwithin(ends, shapely.Point(port.point), 0.002)
            shared = touched.intersection(tread, grid_size=1e-6)
            if not nearby.any() or shared.area < 1e-5:
                continue
            if (
                line.intersection(stair.footprint).difference(tread.buffer(2e-6)).length
                > 0.002
            ):
                continue
            cells_at_port = shapely.intersects(cells, tread)
            nodes = np.flatnonzero(
                np.r_[cells_at_port, False] | np.r_[False, cells_at_port]
            )
            contacts.append(
                StairContact(int(np.argmax(nearby)), nodes, port.elevation, shared)
            )
            break
        else:
            return None
    return contacts


def water_clearance(source, floors, points):
    sites = shapely.points(points)
    distances = np.stack(
        [shapely.distance(sites, footprint) for footprint, _ in floors]
    )
    closest = distances.min(axis=0)
    heights = np.full(len(points), -np.inf)
    for (footprint, body), distance in zip(floors, distances, strict=True):
        nearest = distance <= closest + 1e-6
        if not nearest.any():
            continue
        xy = shapely.get_coordinates(
            shapely.get_point(shapely.shortest_line(sites[nearest], footprint), 1)
        )
        lonlat = xy / source.metres + [source.lon, source.lat]
        heights[nearest] = np.maximum(heights[nearest], body.level_at(lonlat))
    return heights + FLOOR_ABOVE_WATER_M


def water_deck_deficit(overlap, source_triangles, span):
    wet = shapely.area(overlap) > 0
    xy, owners = shapely.get_coordinates(overlap[wet], return_index=True)
    if not len(xy):
        return -np.inf
    triangles = source_triangles[wet][owners]
    weights = triangle_weights(triangles[:, :, :2], xy)
    bottom = (weights * triangles[:, :, 2]).sum(axis=1)
    return (bottom - span.height(xy)).max()


def navigation_deck_lift(source, deck, bodies):
    channel, headroom = deck.navigation
    protected = channel.intersection(deck.footprint)
    deficit = -np.inf
    for body in bodies:
        overlap = protected.intersection(body.footprint)
        if overlap.area <= 1e-10:
            continue
        vertices, faces = body.mesh(source, overlap)
        triangles = vertices[faces]
        areas = shapely.polygons(triangles[:, :, :2])
        deficit = max(deficit, water_deck_deficit(areas, triangles, deck.span))
    error = DECK_PROFILE_ERROR_M if deck.span.crown is not None else 0
    return deficit + headroom + deck.thickness + error


def fit_water_clearance(source, decks, floors):
    if not floors:
        return decks
    connected = {
        id(deck) for deck in connected_bridge_crossings(source.features, decks)
    }
    eligible = [
        deck for deck in decks if id(deck) in connected or deck.navigation is not None
    ]
    bodies = tuple({id(body): body for _, body in floors}.values())
    lifts = {
        id(deck): max(0.0, navigation_deck_lift(source, deck, bodies))
        for deck in eligible
        if deck.navigation is not None
    }
    for footprint, body in floors:
        nearby = [c for c in eligible if c.footprint.intersects(footprint)]
        if not nearby:
            continue
        vertices, faces = body.mesh(source, footprint)
        triangles = vertices[faces]
        areas = shapely.polygons(triangles[:, :, :2])
        valid = shapely.area(areas) > 1e-10
        triangles, areas = triangles[valid], areas[valid]
        index = shapely.STRtree(areas)
        for deck in nearby:
            hits = index.query(deck.footprint, "intersects")
            overlap = shapely.intersection(areas[hits], deck.footprint)
            water_triangles = triangles[hits]
            freeboard = (
                INFERRED_ROAD_FREEBOARD_M
                if deck.inferred_carriageway
                else UNDERSIDE_ABOVE_WATER_M
            )
            rise = water_deck_deficit(overlap, water_triangles, deck.span) + freeboard
            lift = float(rise + deck.thickness)
            lifts[id(deck)] = max(lift, lifts.get(id(deck), 0.0))
    return [
        replace(deck, span=replace(deck.span, elevation=deck.span.elevation + lift))
        if (lift := lifts.get(id(deck), 0.0)) > 0
        else deck
        for deck in decks
    ]


def _span_ends(span):
    return np.stack((span.origin, span.origin + span.length * span.direction))


def align_walkway_profiles(features, decks, water):
    if not any(deck.follows_path for deck in decks):
        return decks
    endpoints, routes = bridge_routes(features)
    peers = [
        (deck.layer, deck.span, _span_ends(deck.span))
        for deck in decks
        if not deck.follows_path
        and any(
            mode == "pedestrian"
            for _, mode, _ in crossing_routes(deck, endpoints, routes)
        )
    ]
    result = []
    for deck in decks:
        if not deck.follows_path:
            result.append(deck)
            continue
        ends = _span_ends(deck.span)
        nearby = []
        for level, span, other in peers:
            along = span.direction @ deck.span.direction
            if level != deck.layer or abs(along) < 0.9:
                continue
            aligned = other if along > 0 else other[::-1]
            if np.linalg.norm(ends - aligned, axis=1).max() > 3 * ROAD_WIDTH["path"]:
                continue
            approaches = shapely.linestrings(np.stack((ends, aligned), axis=1))
            if shapely.length(shapely.intersection(approaches, water)).max() <= 1e-6:
                nearby.append(
                    replace(
                        deck.span,
                        elevation=float(span.height(deck.span.origin)),
                        grade=float(span.grade_at(deck.span.origin) * along),
                    )
                )
        result.append(replace(deck, span=nearby[0]) if len(nearby) == 1 else deck)
    return result


def _retry_parallel_banks(decks, junctions, spans, fit_banks, *, clearance=None):
    """Try one common bank level for neighbouring inferred road and foot spans."""
    joined = {id(span) for span in spans}
    roads = [
        deck
        for deck in decks
        if deck.inferred_carriageway and id(deck.span) not in joined
    ]
    if not roads:
        return decks, junctions, spans
    index = shapely.STRtree([road.footprint for road in roads])
    trial = list(decks)
    required = joined.copy()
    for i, walk in enumerate(decks):
        if (
            walk.outline_id is not None
            or not walk.walk_surfaces
            or not walk.pavement.is_empty
            or walk.stair_route is not None
            or walk.span.crown is not None
        ):
            continue
        ends = _span_ends(walk.span)
        peers = []
        for j in index.query(walk.footprint, "dwithin", BANK_SHOULDER_M):
            road = roads[j]
            if (
                road.layer != walk.layer
                or abs(road.span.direction @ walk.span.direction) < 0.9
            ):
                continue
            # Along the road the spans must overlap, not follow one another.
            stations = (ends - road.span.origin) @ road.span.direction
            if stations.max() <= 0 or stations.min() >= road.span.length:
                continue
            peers.append(road)
        if len(peers) != 1:
            continue
        elevations = walk.span.height(ends)
        target = peers[0].span.height(ends)
        delta = target - elevations
        if not np.any(delta):
            continue
        lift = float(np.min(delta))
        if lift > 0:
            span = replace(walk.span, elevation=walk.span.elevation + lift)
            trial[i] = replace(walk, span=span)
        else:
            if clearance is None or walk.navigation is not None:
                continue
            grade = float((target[1] - target[0]) / walk.span.length)
            if abs(grade) > MAXIMUM_GRADE:
                continue
            span = replace(walk.span, elevation=float(target[0]), grade=grade)
            trial[i] = clearance(replace(walk, span=span))
        required.update((id(walk.span), id(peers[0].span)))
    if required != joined:
        patches, fitted = fit_banks(trial)
        accepted = {id(span) for span in fitted}
        if all(
            id(new.span) in accepted
            for old, new in zip(decks, trial, strict=True)
            if id(old.span) in required
        ):
            return trial, patches, fitted
    return decks, junctions, spans


def _ground_passage_axes(source, domain):
    for name, geom, tags in source.features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") == "steps"
        ):
            continue
        width = at_grade_width(tags)
        if width is None or not geom.geom_type.endswith("LineString"):
            continue
        for path in shapely.get_parts(geom.intersection(domain)):
            if path.geom_type == "LineString":
                yield path, width, path_material(tags), 0


def _layered_passage_axes(source, domain):
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None:
        return
    lower_domain = ("land", -1, "", "", False)
    mouths = {
        portal.structure
        for portal in graph.portals
        if portal.structure.domain == lower_domain
        and "walk" in portal.enter_modes & portal.exit_modes
    }
    if not mouths:
        return
    for path in graph.paths:
        if (
            path.attributes.kind != "path"
            or path.attributes.domain != lower_domain
            or "walk" not in path.attributes.public_modes
            or path.nodes[0] not in mouths
            or path.nodes[-1] not in mouths
            or path.nodes[0] == path.nodes[-1]
        ):
            continue
        points = source.metric(
            *np.asarray([geography(node.point) for node in path.nodes]).T
        )
        axis = shapely.LineString(points)
        if axis.is_simple and domain.covers(axis):
            tags = dict(path.attributes.tags)
            yield axis, path_width(tags), path_material(tags), -1


def _bridge_tunnel_axes(source, crossings, domain, water):
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None:
        return
    reach = CLEARANCE_M / MAXIMUM_GRADE
    for tunnel in walk_tunnel_routes(graph, source.metric):
        axis = tunnel.axis
        cover = tuple(transverse_contacts(axis, crossings, water, minimum_approach=0))
        if not any(max(a, axis.length - b) <= 2 * tunnel.width for _, a, b in cover):
            continue
        start, end = (substring(path, 0, reach) for path in tunnel.approaches)
        line = shapely.LineString([*start.coords[:0:-1], *axis.coords, *end.coords[1:]])
        if line.is_simple and domain.covers(line):
            yield line, tunnel.width, tunnel.material, tunnel.layer


def passage_routes(source, crossings, domain, water, floors, blocked, stairs):
    if not len(floors):
        return []
    routes = []
    seen = set()
    occupied = shapely.Polygon()
    interior = domain.buffer(-1)
    outdoor = chain(
        _ground_passage_axes(source, interior), _layered_passage_axes(source, interior)
    )
    tunnels = _bridge_tunnel_axes(source, crossings, interior, water)
    paths = chain(
        ((*route, False) for route in outdoor), ((*route, True) for route in tunnels)
    )
    for path, width, material, layer, mapped_tunnel in paths:
        contacts = list(transverse_contacts(path, crossings, water))
        if not contacts:
            continue
        line = path
        if not layer:
            start = max(0, min(a for _, a, _ in contacts) - PROFILE_REACH_M)
            end = min(path.length, max(b for _, _, b in contacts) + PROFILE_REACH_M)
            line = substring(path, start, end)
            line = clear_approach_tails(
                line, width, occupied, crossings, water, contacts
            )
        if line is None:
            continue
        key = shapely.normalize(line)
        if key in seen:
            continue
        seen.add(key)
        sampled = route_sections(line, width, spread_miters=bool(layer))
        if sampled is None:
            continue
        station, sections, cells, footprint = sampled
        if (
            footprint.intersects(water)
            or footprint.intersection(blocked.union(occupied)).area > 1e-5
        ):
            continue
        ports = stair_contacts(line, cells, footprint, stairs)
        if ports is None:
            continue
        ceilings = []
        for i, bridge in enumerate(crossings):
            cells_under = shapely.intersects(cells, bridge.footprint)
            if not cells_under.any():
                continue
            columns = np.flatnonzero(
                np.r_[cells_under, False] | np.r_[False, cells_under]
            )
            top = bridge.span.height(sections[columns]).min(axis=1)
            ceilings.append((i, columns, top - bridge.thickness - CLEARANCE_M - 0.02))
        if not ceilings:
            continue
        centres = sections.mean(axis=1)
        level = water_clearance(source, floors, centres)
        lower = np.full(len(station), -np.inf)
        near = shapely.dwithin(shapely.points(centres), water, 12)
        lower[near] = level[near]
        for _, columns, _ in ceilings:
            lower[columns] = level[columns]
        routes.append(
            PassageRoute(
                line,
                station,
                sections,
                footprint,
                tuple(ceilings),
                lower,
                material,
                tuple(ports),
                layer,
                mapped_tunnel,
            )
        )
        occupied = occupied.union(footprint, grid_size=1e-6)
    return routes


def solve_profiles(routes, samples, crossings, minimum, *, fixed_decks=False):
    count = sum(len(p.prior) for p in samples)
    variables = count * 2 + len(crossings)
    weights = np.r_[
        np.zeros(count), np.ones(count), [c.footprint.area for c in crossings]
    ]
    limits = [(None, None)] * count + [(0, None)] * count
    limits += [(float(z), float(z) if fixed_decks else None) for z in minimum]
    rhs, rows, columns, values = [], [], [], []

    def constraint(index, coefficients, value):
        rows.extend([len(rhs)] * len(index))
        columns.extend(index)
        values.extend(coefficients)
        rhs.append(value)

    first = 0
    for route, pavement in zip(routes, samples, strict=True):
        z = pavement.prior
        low, high = pavement.offset_bounds()
        end = first + len(z)
        for i in np.flatnonzero(np.isfinite(route.floor)):
            limits[first + i] = (float(route.floor[i] - low[i]), None)
        pins = {first: z[0], end - 1: z[-1]}
        for contact in route.stair_contacts:
            nodes = first + contact.sections
            if contact.elevation is None:
                for node in nodes[1:]:
                    constraint([nodes[0], node], [1, -1], 0)
                    constraint([nodes[0], node], [-1, 1], 0)
            else:
                if contact.end is not None:
                    pins[first if contact.end == 0 else end - 1] = contact.elevation
                pins.update((node, contact.elevation) for node in nodes)
        for i, height in pins.items():
            if limits[i][0] is not None and height < limits[i][0]:
                return None
            limits[i] = (float(height), float(height))
        for i, h in enumerate(z, start=first):
            constraint([i, count + i], [1, -1], h)
            constraint([i, count + i], [-1, -1], -h)
        step = np.diff(route.station)
        grade_limits = np.full(len(step), MAXIMUM_GRADE)
        for interval in route.level_intervals:
            left, right = np.searchsorted(route.station, interval)
            if (
                not 0 <= left < right < len(route.station)
                or not np.array_equal(route.station[[left, right]], interval)
                or np.ptp(
                    pavement.offsets[
                        (pavement.sections >= left) & (pavement.sections <= right)
                    ]
                )
                > 1e-7
            ):
                return None
            grade_limits[left:right] = 0.0
        panels, gains, biases = pavement.longitudinal_grade_terms(route)
        for panel, gain, bias in zip(panels, gains, biases, strict=True):
            i = first + panel
            for sign in (1, -1):
                constraint(
                    [i, i + 1],
                    [-sign * gain, sign * gain],
                    grade_limits[panel] - sign * bias,
                )
        for i, (a, b) in enumerate(pairwise(step), start=first):
            for sign in (1, -1):
                constraint(
                    [i, i + 1, i + 2],
                    np.array([1 / a, -1 / a - 1 / b, 1 / b]) * sign,
                    GRADE_CHANGE_PER_M * (a + b) / 2,
                )
        for crossing, nodes, ceiling in route.ceilings:
            for node, zmax in zip(nodes, ceiling, strict=True):
                constraint(
                    [first + node, 2 * count + crossing],
                    [1, -1],
                    zmax - high[node],
                )
        if route.clearance_floors or route.clearance_ceilings:
            for nodes, coefficients, bounds in pavement.clearance_terms(
                route.clearance_floors, route.clearance_ceilings
            ):
                rows.extend(np.repeat(np.arange(len(rhs), len(rhs) + len(bounds)), 3))
                columns.extend((first + nodes).ravel())
                values.extend(coefficients.ravel())
                rhs.extend(bounds)
        first = end
    matrix = coo_matrix((values, (rows, columns)), shape=(len(rhs), variables)).tocsr()
    result = linprog(
        weights,
        A_ub=matrix,
        b_ub=rhs,
        bounds=limits,
        method="highs",
        options={"time_limit": 2.0},
    )
    if not result.success:
        return None
    profiles = np.split(
        result.x[:count], np.cumsum([len(p.prior) for p in samples[:-1]])
    )
    return profiles, result.x[2 * count :]


def floor_mesh(route, z, pavement):
    xyz = np.c_[pavement.points, z[pavement.sections] + pavement.offsets]
    mesh = Mesh(xyz, pavement.triangles)
    breaks = shapely.boundary(shapely.polygons(pavement.points[pavement.triangles]))
    return Passage(
        route,
        SurfaceSampler(mesh, xy_tolerance_m=2e-6, height_tolerance_m=3e-6),
        breaks,
    )


def fit_bridge_levels(
    source,
    crossings,
    domain,
    water,
    vertices,
    quads,
    terrain,
    stairs,
    floors,
    fit_banks,
):
    eligible = connected_bridge_crossings(source.features, crossings)
    if not eligible or water.is_empty:
        return None
    roads_and_rails = shapely.union_all(
        [
            route_area(geom, width)
            for name, geom, tags in source.features
            if name == "transportation"
            and tags.get("class") != "path"
            and (
                width := at_grade_width(tags)
                or (
                    2.1
                    if tags.get("subclass") == "tram" and not tags.get("brunnel")
                    else 0
                )
            )
        ]
    )
    blocked = roads_and_rails.difference(
        shapely.union_all([c.footprint for c in eligible])
    )
    routes = passage_routes(source, eligible, domain, water, floors, blocked, stairs)
    if not routes:
        return None
    # A further lift for underpass clearance can make the bank grades infeasible.
    # Keep the first complete bank fit without claiming a usable passage.
    bank_plan = None

    def fit_trial(decks):
        nonlocal bank_plan
        junctions, spans = fit_banks(decks)
        if bank_plan is None and len(spans) == len(decks):
            bank_plan = decks, junctions, spans, []
        return junctions, spans

    outdoor = [route for route in routes if not route.mapped_tunnel]
    ground = [route for route in outdoor if not route.layer]
    previous = len(routes) + 1
    for group in (routes, outdoor, ground):
        if not group or len(group) == previous:
            continue
        previous = len(group)
        result = _fit_passage_levels(
            group, crossings, eligible, vertices, quads, terrain, fit_trial
        )
        if result is not None:
            return result
    if bank_plan is None:
        return None
    junctions, spans = fit_banks(crossings)
    if len(spans) == len(crossings):
        return crossings, junctions, spans, []
    return bank_plan


def _fit_passage_levels(
    routes, crossings, eligible, vertices, quads, terrain, fit_banks
):
    required = {index for route in routes for index, _, _ in route.ceilings}
    raw_ground = GroundSections(vertices, quads, terrain, ())
    raw = [sample_profile(route, raw_ground) for route in routes]
    first = solve_profiles(routes, raw, eligible, np.zeros(len(eligible)))
    if first is None:
        return None
    _, lift = first
    for _ in range(6):
        elevated = {
            id(c): replace(
                c, span=replace(c.span, elevation=c.span.elevation + float(z))
            )
            for c, z in zip(eligible, lift, strict=True)
        }
        planned = [elevated.get(id(c), c) for c in crossings]
        junctions, spans = fit_banks(planned)
        joined = {id(span) for span in spans}
        if any(
            id(elevated[id(eligible[index])].span) not in joined for index in required
        ):
            return None
        ground = GroundSections(vertices, quads, terrain, junctions)
        samples = [sample_profile(route, ground) for route in routes]
        fitted = solve_profiles(routes, samples, eligible, lift)
        if fitted is None:
            return None
        profiles, needed = fitted
        if np.max(needed - lift) < 1e-6:
            passages = [
                floor_mesh(route, z, pavement)
                for route, z, pavement in zip(routes, profiles, samples, strict=True)
            ]
            return planned, junctions, spans, passages
        lift = needed + np.where(needed > lift + 1e-6, 0.05, 0)
    return None


def bridge_terrain(
    source,
    crossings,
    domain,
    water,
    roads,
    vertices,
    quads,
    terrain,
    stairs,
    floors,
    *,
    walk_edges=(),
):
    features = crossing_features(source.features, crossings)
    decks = deck_bank_contacts(features, crossings, water)
    decks = fit_water_clearance(source, decks, floors)
    aligned = align_walkway_profiles(features, decks, water)
    if any(a is not d for a, d in zip(aligned, decks, strict=True)):
        decks = fit_water_clearance(source, aligned, floors)
    fallback = [
        fitted if original.navigation is not None else original
        for original, fitted in zip(crossings, decks, strict=True)
    ]
    fit_banks = bridge_bank_fitter(
        source, decks, domain, water, roads, vertices, terrain, walk_edges=walk_edges
    )
    plan = fit_bridge_levels(
        source,
        decks,
        domain,
        water,
        vertices,
        quads,
        terrain,
        stairs,
        floors,
        fit_banks,
    )
    if plan is not None:
        decks, junctions, spans, passages = plan
    else:
        junctions, spans = fit_banks(decks)
        decks, junctions, spans = _retry_parallel_banks(
            decks,
            junctions,
            spans,
            fit_banks,
            clearance=lambda deck: fit_water_clearance(source, [deck], floors)[0],
        )
        passages = []
    junctions = list(clip_bank_junctions(junctions, domain))
    joined = {id(span) for span in spans}
    decks = [
        fitted if id(fitted.span) in joined else initial
        for initial, fitted in zip(fallback, decks, strict=True)
    ]
    decks = bank_walk_openings(features, decks, junctions, joined)
    decks = [
        replace(deck, steps=fit_stepped_bridge(source, deck, floors))
        if deck.stair_route is not None
        else deck
        for deck in decks
    ]
    return decks, junctions, spans, passages
