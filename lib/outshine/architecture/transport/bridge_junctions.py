"""Shared grade-limited terrain surfaces at bridgeheads."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import partial

import numpy as np
import shapely
from scipy.sparse import coo_matrix, vstack
from scipy.sparse.csgraph import connected_components
from shapely.ops import substring

from outshine.architecture.transport.bridge_approach import APPROACH_REACH
from outshine.architecture.transport.grade_constraints import LANDING_CROSSFALL
from outshine.architecture.transport.heights import (
    _face_gradients,
    _gradient_weights,
    fit_surface_heights,
)
from outshine.architecture.transport.rail_parameters import (
    TRAM_BED_WIDTH_M,
    TRAM_GRADE_LIMIT,
)
from outshine.architecture.transport.road_grade_contacts import (
    GRADE_CHANGE_PER_M,
    TOLERANCE_M,
    fixed_join_curvature,
    surface_index,
)
from outshine.architecture.transport.route_class import route_class
from outshine.architecture.transport.tram_routes import (
    TRACK_ENVELOPE_M,
    water_tram_links,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import compact_mesh, ordered_rows
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    ROAD_WIDTH,
    at_grade_routes,
    at_grade_width,
    carriageway_footprint,
    partition_ground,
    partition_triangles,
    path_material,
    path_width,
    route_area,
)
from outshine.terrain.lattice import axes, corridor_lattice, terrain_height

BANK_SHOULDER_M = 20.0
BANK_OVERLAY_GRID_M = 1e-6
PATCH_VERTEX_SCALE = 1_000_000


@dataclass(frozen=True)
class BridgeJunction:
    footprint: shapely.Geometry
    mesh: Mesh


@dataclass(frozen=True, slots=True)
class _BankMouth:
    edge: shapely.LineString
    course: shapely.LineString
    contact: tuple[float, float]


def crossing_features(features, crossings):
    return merge_bridge_context(
        features, (row for deck in crossings for row in deck.route_context)
    )


def merge_bridge_context(features, context):
    context = tuple(context)
    if not context:
        return features

    def identity(row):
        name, shape, tags = row
        return (
            name,
            shape,
            tags.get("class"),
            tags.get("subclass"),
            tags.get("layer"),
            tags.get("brunnel"),
        )

    rows = list(features)
    seen = {identity(row) for row in rows}
    for row in context:
        key = identity(row)
        if key not in seen:
            rows.append(row)
            seen.add(key)
    return rows


def bridge_bank_fitter(
    source, decks, domain, water, roads, vertices, terrain, *, walk_edges=(), topology=None
):
    crop = domain
    features = crossing_features(source.features, decks)
    surface = getattr(source, "road_terrain", None)
    if surface is not None and any(
        shapely.dwithin(deck.footprint, domain.boundary, BANK_SHOULDER_M)
        or shapely.dwithin(approach_core(deck), domain.boundary, BANK_SHOULDER_M)
        for deck in decks
    ):
        reach = BANK_SHOULDER_M
        for deck in decks:
            if not deck.footprint.intersects(domain):
                continue
            if deck.axis is None:
                if not deck.requires_bank_fit:
                    continue
                span = deck.span
                mouths = shapely.points(
                    [span.origin, span.origin + span.length * span.direction]
                )
            else:
                mouths = shapely.points([deck.axis.coords[0], deck.axis.coords[-1]])
            outside = shapely.distance(mouths, domain).max()
            if outside > 0 and (
                outside <= APPROACH_REACH or deck.outline_id is not None
            ):
                reach = max(reach, float(outside) + 2 * BANK_SHOULDER_M)
        support = domain.buffer(reach, join_style="mitre")
        if grid := surface.grid(max(abs(bound) for bound in support.bounds)):
            outside = support.difference(domain)
            routes = [
                (geom, tags)
                for layer, geom, tags in features
                if layer == "transportation" and geom.intersects(outside)
            ]
            roads = {
                name: area.union(roads[name])
                for name, area in at_grade_routes(routes, outside).items()
            }
            water = shapely.union_all(
                [
                    water,
                    *(
                        shapely.make_valid(geom).intersection(outside)
                        for layer, geom, _ in source.features
                        if layer == "water" and geom.intersects(outside)
                    ),
                ]
            )
            vertices = grid[0]
            terrain = partial(terrain_height, vertices)
            domain = support
    return partial(
        bridge_junctions,
        features,
        domain=domain,
        crop=crop,
        walk_edges=walk_edges,
        topology=topology,
        water=water,
        roads=roads,
        vertices=vertices,
        terrain=terrain,
    )


def bank_ground_cut(footprint, decks):
    """Remove base terrain left between a rounded bank rim and its deck."""
    if footprint.is_empty or not decks:
        return footprint
    # Either boundary can round toward the other. Keep the rest of the bed intact.
    seams = shapely.union_all(shapely.boundary(decks))
    contact = seams.buffer(TOLERANCE_M).intersection(footprint.buffer(2 * TOLERANCE_M))
    return footprint.union(contact)


def clip_bank_junctions(junctions, extent):
    for junction in junctions:
        if extent.covers(junction.footprint):
            yield junction
            continue
        footprint = junction.footprint.intersection(extent)
        if footprint.area == 0:
            continue
        mesh = junction.mesh
        clipped = partition_triangles(
            mesh.vertices,
            mesh.triangles,
            np.zeros(len(mesh.triangles), dtype=int),
            {0: "outside", 1: "bank"},
            {1: footprint},
        )
        kept = [points[faces] for name, points, faces in clipped if name == "bank"]
        if kept:
            xyz = np.concatenate(kept).reshape(-1, 3)
            yield BridgeJunction(
                footprint, Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
            )


def _bank_walk_pavement(features, crossings, junctions, ground_ends, roads):
    if not crossings or not ground_ends:
        return {}, {}
    banks = shapely.STRtree([junction.footprint for junction in junctions])
    decks = defaultdict(list)
    for crossing in crossings:
        paths = crossing.path_areas
        if (
            crossing.layer <= 0
            or not paths
            or crossing.steps is not None
            or crossing.road_access is not None
        ):
            continue
        adjacent = banks.query(crossing.footprint, "dwithin", distance=TOLERANCE_M)
        if len(adjacent):
            decks[crossing.layer].append(
                (
                    crossing,
                    shapely.union_all(paths),
                    shapely.union_all(banks.geometries[adjacent]),
                )
            )
    if not decks:
        return {}, {}
    connections = shapely.STRtree(shapely.points(tuple(ground_ends)))
    carriageways = carriageway_footprint(roads)
    carried = {}
    deck_walks = defaultdict(list)
    for geometry, tags in features:
        layer = tags.get("layer", 0)
        if (
            layer not in decks
            or tags.get("brunnel")
            or tags.get("indoor") in (1, "1", "yes", "true")
            or tags.get("subclass") in {"corridor", "platform", "steps"}
            or route_class(tags) != "path"
            or not geometry.geom_type.endswith("Polygon")
        ):
            continue
        material = path_material(tags)
        supported, covered = [], []
        for area in polygons(shapely.make_valid(geometry)):
            contacts = [
                (crossing, paths, bank)
                for crossing, paths, bank in decks[layer]
                if area.intersection(paths).length > TOLERANCE_M
            ]
            associated = shapely.union_all([bank for _, _, bank in contacts])
            grounded = [
                piece
                for piece in polygons(area.intersection(associated))
                if connections.query(piece, "dwithin", distance=TOLERANCE_M).size
            ]
            if grounded:
                supported.extend(grounded)
                for crossing, paths, _ in contacts:
                    surface = shapely.union_all(
                        list(polygons(area.intersection(crossing.footprint)))
                    )
                    covered.append(surface)
                    added = surface.difference(paths.union(crossing.pavement))
                    if not added.is_empty:
                        deck_walks[id(crossing)].append((material, added))
        if not supported:
            continue
        bank = shapely.union_all(supported)
        roads[material] = shapely.union_all(
            [roads[material], bank.difference(carriageways)], grid_size=1e-6
        )
        carried[id(geometry)] = shapely.union_all([bank, *covered])
    return carried, deck_walks


def pave_tram_approaches(roads, track_paving, junction_area, routes, reserved):
    """Close compact paving gaps without taking usable pedestrian islands."""
    pavement = polygonal_area(track_paving.intersection(junction_area, grid_size=1e-6))
    paved = polygonal_area(roads["road"].union(pavement, grid_size=1e-6))
    gaps = [
        shapely.Polygon(ring)
        for part in polygons(paved)
        for ring in part.interiors
        if ring.intersects(pavement)
    ]
    if gaps:
        protected = shapely.STRtree(reserved)
        swept = shapely.union_all(
            [route_area(line, TRACK_ENVELOPE_M) for _, line in routes]
        )
        path_width = ROAD_WIDTH["path"]
        infill = [
            gap
            for gap in gaps
            if 2 * shapely.minimum_bounding_radius(gap) <= TRACK_ENVELOPE_M + path_width
            and junction_area.covers(gap)
            and not protected.query(gap, predicate="intersects").size
            and gap.difference(swept).buffer(-path_width / 2).is_empty
        ]
        if infill:
            paved = shapely.union_all([paved, *infill], grid_size=1e-6)
            pavement = shapely.union_all([pavement, *infill], grid_size=1e-6)
    roads["road"] = paved
    roads["unpaved road"] = roads["unpaved road"].difference(pavement)


def junction_pavement(features, crossings, junctions, joined_spans, roads):
    if not junctions:
        return {}, crossings
    approach_area = shapely.union_all([j.footprint for j in junctions])
    served = [c for c in crossings if any(c.span is s for s in joined_spans)]
    endpoints, _ = bridge_routes(("transportation", g, tags) for g, tags in features)
    carried, deck_walks = _bank_walk_pavement(
        features, served, junctions, endpoints["pedestrian"], roads
    )
    for geom, tags in features:
        kind = route_class(tags)
        width = path_width(tags) if kind == "path" else ROAD_WIDTH.get(kind)
        if (
            width is None
            or tags.get("brunnel") != "bridge"
            or not geom.geom_type.endswith("LineString")
        ):
            continue
        material = path_material(tags) if kind == "path" else "road"
        neighbors = endpoints["pedestrian" if kind == "path" else "road"]
        parts = []
        for route in shapely.get_parts(geom):
            matched = []
            inferred = False
            for crossing in served:
                if tags.get("layer", 1) != crossing.layer:
                    continue
                overlap = route.intersection(crossing.footprint)
                if kind != "path" and _mapped_road_bank(
                    route, crossing, neighbors, width, overlap.length
                ):
                    matched.append(overlap)
                elif overlap.length > route.length / 2:
                    matched.append(route)
                    inferred |= crossing.inferred_carriageway
            if not matched:
                continue
            parts.extend((*matched, route.intersection(approach_area)))
            surface = approach_pavement(route, neighbors, width)
            if inferred and material == "road":
                surface = surface.union(
                    route_area(route_with_banks(route, neighbors), width)
                )
            fitted = shapely.get_parts(surface.intersection(approach_area))
            paved = fitted[shapely.get_dimensions(fitted) == 2]
            roads[material] = shapely.union_all(
                [roads[material], *paved], grid_size=1e-6
            )
        if parts:
            carried[id(geom)] = shapely.union_all(parts)
    fitted = [
        replace(crossing, walk_surfaces=(*crossing.walk_surfaces, *new_walks))
        if (new_walks := deck_walks.get(id(crossing)))
        else crossing
        for crossing in crossings
    ]
    return carried, fitted


def route_with_banks(route, endpoints):
    first = endpoints.get(route.coords[0], ())
    last = endpoints.get(route.coords[-1], ())
    return shapely.line_merge(shapely.union_all([route, *first, *last]))


def approach_pavement(route, banks, width):
    course = route_with_banks(route, banks)
    parts = [route_area(course, width)]
    if course.geom_type == "MultiLineString":
        for end, inside in (
            (route.coords[0], route.coords[1]),
            (route.coords[-1], route.coords[-2]),
        ):
            for leg in banks.get(end, ()):
                outside = leg.coords[1] if leg.coords[0] == end else leg.coords[-2]
                turn = shapely.LineString((inside, end, outside))
                parts.append(route_area(turn, width))
    return shapely.union_all(parts).intersection(route.buffer(width / 2))


def pedestrian_area_ports(routes, ends, areas):
    if not areas:
        return
    index = shapely.STRtree(areas)
    approaches = defaultdict(dict)
    for group in routes.values():
        for line, mode, width, _ in group:
            if mode != "pedestrian":
                continue
            for end, inside in (
                (line.coords[0], line.coords[1]),
                (line.coords[-1], line.coords[-2]),
            ):
                if end not in ends:
                    approaches[end][shapely.normalize(line)] = (inside, width)
    for end, incoming in approaches.items():
        if len(incoming) != 1:
            continue
        ((inside, width),) = incoming.values()
        delta = np.subtract(end, inside)
        length = np.linalg.norm(delta)
        if length == 0:
            continue
        direction = delta / length
        near, middle, far = end + np.array([0.5, 1.0, 2.0])[:, None] * width * direction
        path = shapely.LineString([end, far])
        approach = shapely.LineString([near, far])
        mouth = route_area(shapely.LineString([middle, far]), width)
        matches = index.geometries[index.query(mouth, predicate="covered_by")]
        landings = {area for area in matches if area.covers(approach)}
        if len(landings) == 1:
            ends[end] = [path]


def _bridge_mode(kind, tags):
    if tags.get("subclass") == "tram":
        return "tram"
    if kind == "path":
        return "pedestrian" if tags.get("subclass") != "steps" else None
    return "road" if kind in ROAD_WIDTH else None


def bridge_routes(features):
    ends, routes = {"road": {}, "pedestrian": {}}, {}
    road_fragments = defaultdict(set)
    pedestrian_areas = set()
    for name, geom, tags in features:
        if name != "transportation":
            continue
        kind = route_class(tags)
        if isinstance(geom, (shapely.Polygon, shapely.MultiPolygon)):
            if (
                kind == "path"
                and tags.get("subclass") == "pedestrian"
                and at_grade_width(tags) is not None
                and tags.get("access") not in ("no", "private")
                and tags.get("foot") not in ("no", "private")
            ):
                pedestrian_areas.update(
                    shapely.get_parts(shapely.normalize(shapely.make_valid(geom)))
                )
            continue
        if type(geom) not in (shapely.LineString, shapely.MultiLineString):
            continue
        mode = _bridge_mode(kind, tags)
        if mode is None:
            continue
        parts = (geom,) if type(geom) is shapely.LineString else shapely.get_parts(geom)
        for line in parts:
            if line.is_empty:
                continue
            if tags.get("brunnel") == "bridge":
                width = (
                    path_width(tags) if mode == "pedestrian" else ROAD_WIDTH.get(kind)
                )
                level = tags.get("layer", 1)
                if mode == "road":
                    road_fragments[level, kind].add(shapely.normalize(line))
                else:
                    routes.setdefault(level, []).append((line, mode, width, kind))
            elif mode != "tram" and at_grade_width(tags) is not None:
                coords = line.coords
                for end in (coords[0], coords[-1]):
                    ends[mode].setdefault(end, []).append(line)
    for (level, kind), fragments in sorted(road_fragments.items()):
        axis = shapely.line_merge(
            shapely.MultiLineString(sorted(fragments, key=lambda line: line.wkb))
        )
        routes.setdefault(level, []).extend(
            (line, "road", ROAD_WIDTH[kind], kind) for line in shapely.get_parts(axis)
        )
    pedestrian_area_ports(
        routes, ends["pedestrian"], sorted(pedestrian_areas, key=lambda area: area.wkb)
    )
    return ends, routes


def complete_bank_contacts(topology, extent, water, context):
    """Recover only matching ground approaches beyond a cropped bridge."""
    ends, routes = topology
    if context is None:
        return {}
    missing = {
        (mode, end)
        for parts in routes.values()
        for line, mode, _, _ in parts
        if mode in ends and line.intersects(extent) and line.intersects(water)
        for end in (line.coords[0], line.coords[-1])
        if end not in ends[mode] and not extent.covers(shapely.Point(end))
    }
    contacts = defaultdict(list)
    if not missing:
        return contacts
    for name, shape, tags in context():
        if name != "transportation" or not shape.geom_type.endswith("LineString"):
            continue
        if tags.get("brunnel") or at_grade_width(tags) is None:
            continue
        mode = _bridge_mode(route_class(tags), tags)
        if mode not in ends:
            continue
        for line in shapely.get_parts(shape):
            if line.is_empty:
                continue
            for end in (line.coords[0], line.coords[-1]):
                if (mode, end) in missing:
                    ends[mode].setdefault(end, []).append(line)
                    contacts[mode, end].append((name, line, tags))
    return contacts


def _continues_past_bank(route, crossing, banks, width):
    ends = np.asarray(route.coords)[[0, -1]]
    contacts = [tuple(point) in banks for point in ends]
    if sum(contacts) != 1:
        return False
    stations = (ends - crossing.span.origin) @ crossing.span.direction
    bank, continuing = stations if contacts[0] else stations[::-1]
    length = crossing.span.length
    return (abs(bank) <= width and continuing > length + width) or (
        abs(bank - length) <= width and continuing < -width
    )


def _mapped_road_bank(route, crossing, banks, width, overlap):
    if crossing.inferred_carriageway or overlap <= width:
        return False
    span = crossing.span
    if overlap > span.length / 2 and _continues_past_bank(
        route, crossing, banks, width
    ):
        return True
    if crossing.outline_id is None:
        return False
    # A mapped deck can carry a short route that joins its main carriageway inland.
    deck_width = crossing.footprint.area / span.length
    local_banks = {
        end: banks[end]
        for end in (route.coords[0], route.coords[-1])
        if end in banks and crossing.footprint.dwithin(shapely.Point(end), width)
    }
    for gates in route_bank_edges(crossing, route, width, local_banks):
        for gate in gates:
            station = (
                np.asarray(gate.centroid.coords[0]) - span.origin
            ) @ span.direction
            if min(abs(station), abs(station - span.length)) <= deck_width:
                return True
    return False


def crossing_routes(crossing, endpoints, routes, *, partial_roads=False):
    path_areas = crossing.path_areas
    for route, mode, width, _ in routes.get(crossing.layer, ()):
        minimum = crossing.span.length / 2
        overlap = route.intersection(crossing.footprint).length
        if (
            partial_roads
            and mode == "road"
            and _mapped_road_bank(route, crossing, endpoints[mode], width, overlap)
        ):
            yield route, mode, width
            continue
        if overlap <= minimum:
            continue
        if mode == "tram" or (
            (
                mode == "road"
                or crossing.pavement.is_empty
                or any(
                    route.intersection(surface).length > minimum
                    for surface in path_areas
                )
            )
            and all(
                end in endpoints[mode] for end in (route.coords[0], route.coords[-1])
            )
        ):
            yield route, mode, width


def connected_bridge_crossings(features, crossings, *, topology=None):
    if topology is None:
        topology = bridge_routes(crossing_features(features, crossings))
    endpoints, routes = topology
    return [
        crossing
        for crossing in crossings
        if any(crossing_routes(crossing, endpoints, routes))
    ]


def bridge_path_tags(features, *, approaches=False):
    return {
        (tags.get("layer", 0 if approaches else 1), line): tags
        for name, geometry, tags in features
        if name == "transportation"
        and route_class(tags) == "path"
        and (not tags.get("brunnel") if approaches else tags.get("brunnel") == "bridge")
        and geometry.geom_type.endswith("LineString")
        for line in shapely.get_parts(geometry)
    }


def deck_bank_contacts(features, crossings, water, *, topology=None):
    if water.is_empty or not crossings:
        return crossings
    shapely.prepare(water)
    endpoints, routes = topology if topology is not None else bridge_routes(features)
    walk_tags = bridge_path_tags(features)
    planned = []
    for crossing in crossings:
        deck = crossing.footprint
        paving = [crossing.pavement]
        walks = list(crossing.walk_surfaces)
        mouths = [crossing.bank_contact]
        for route, mode, width in crossing_routes(
            crossing, endpoints, routes, partial_roads=True
        ):
            if mode == "tram":
                continue
            connected = route_with_banks(route, endpoints[mode])
            nearby = crossing.footprint.buffer(width / 2, quad_segs=2)
            contact = route_area(connected, width).intersection(nearby)
            if mode == "road" and not crossing.inferred_carriageway:
                paving.append(contact.intersection(deck))
            # A side extension can run the full span while its mouths are at the banks.
            terminals = shapely.MultiPoint((route.coords[0], route.coords[-1]))
            at_bank = terminals.buffer(width, quad_segs=2)
            for extension in shapely.get_parts(
                contact.difference(deck, grid_size=BANK_OVERLAY_GRID_M)
            ):
                if not water.intersects(extension):
                    continue
                wet = extension.intersection(water)
                # A strip within the snap uncertainty cannot certify a bank crossing.
                if wet.area <= wet.length * BANK_OVERLAY_GRID_M:
                    continue
                dry = extension.difference(water)
                if dry.area <= dry.length * BANK_OVERLAY_GRID_M:
                    continue
                joined = deck.union(extension, grid_size=BANK_OVERLAY_GRID_M)
                if joined.geom_type == "Polygon":
                    deck = joined
                    mouths.append(extension.intersection(at_bank))
                    if mode == "road":
                        paving.append(extension)
                    else:
                        walks.append(
                            (path_material(walk_tags[crossing.layer, route]), extension)
                        )
        if deck is not crossing.footprint or len(paving) > 1:
            crossing = replace(
                crossing,
                footprint=shapely.orient_polygons(deck),
                pavement=shapely.union_all(paving),
                walk_surfaces=tuple(walks),
                bank_contact=shapely.union_all(mouths),
            )
        planned.append(crossing)
    return planned


def _bank_openings(leg, footprint, rim, width):
    start = shapely.Point(leg.coords[0])
    if not shapely.dwithin(footprint, start, 2e-6):
        return ()
    covered = [
        part
        for part in shapely.get_parts(leg.intersection(footprint))
        if shapely.dwithin(part, start, 2e-6)
    ]
    stations = shapely.line_locate_point(
        leg, shapely.points(shapely.get_coordinates(covered))
    )
    station = float(stations.max(initial=0))
    if station >= leg.length - 2e-6:
        return ()
    exit_point = leg.interpolate(station)
    tail = substring(leg, 0, min(station + width, leg.length))
    gate = shapely.line_merge(rim.intersection(route_area(tail, width)))
    return [
        part
        for part in shapely.get_parts(gate)
        if part.geom_type == "LineString" and shapely.dwithin(part, exit_point, 2e-6)
    ]


def _bank_mouths(crossing, route, width, banks):
    footprint = crossing.footprint
    rim = footprint.boundary
    for approach in (shapely.reverse(route), route):
        end = approach.coords[-1]
        mouths = []
        for leg in banks.get(end, ()):
            leg = shapely.reverse(leg) if leg.coords[-1] == end else leg
            trace = shapely.LineString([*approach.coords, *list(leg.coords)[1:]])
            covered = max(
                (
                    part
                    for part in shapely.get_parts(trace.intersection(footprint))
                    if part.geom_type == "LineString"
                ),
                key=lambda part: part.length,
                default=None,
            )
            if covered is None:
                continue
            exits = [shapely.Point(covered.coords[i]) for i in (0, -1)]
            exit_point = max(exits, key=trace.project)
            if not shapely.dwithin(rim, exit_point, 2e-6):
                continue
            station = trace.project(exit_point)
            tail = substring(
                trace,
                max(0, station - 2 * width),
                min(trace.length, station + 2 * width),
            )
            gate = shapely.line_merge(rim.intersection(route_area(tail, width)))
            mouths.extend(
                _BankMouth(edge, trace, exit_point.coords[0])
                for edge in shapely.get_parts(gate)
                if edge.geom_type == "LineString"
                and shapely.dwithin(edge, exit_point, TOLERANCE_M)
            )
        yield mouths


def route_bank_edges(crossing, route, width, banks):
    for mouths in _bank_mouths(crossing, route, width, banks):
        yield [mouth.edge for mouth in mouths]


def bank_constraints(crossings, endpoints, routes, roads, trams, compact=()):
    edges = []
    paving = [carriageway_footprint(roads)]
    sidewalks = []
    tram_beds = defaultdict(list)
    for crossing, route in trams:
        tram_beds[id(crossing)].append(route_area(route, TRAM_BED_WIDTH_M))
    cores, profiles = [], []
    for crossing in crossings:
        rim = crossing.footprint.boundary
        contacts = [rim.intersection(area) for area in tram_beds[id(crossing)]]
        path_areas = crossing.path_areas
        contacts_at_both_ends = bool(contacts)
        profile_roads = (
            crossing.span.crown is None
            and not crossing.inferred_carriageway
            and not crossing.pavement.is_empty
        )
        paved = crossing.pavement.buffer(TOLERANCE_M) if profile_roads else None
        for route, mode, width in crossing_routes(
            crossing, endpoints, routes, partial_roads=True
        ):
            if mode != "road" and (mode != "pedestrian" or not path_areas):
                continue
            mouths = tuple(_bank_mouths(crossing, route, width, endpoints[mode]))
            openings = [[mouth.edge for mouth in bank] for bank in mouths]
            if mode == "road" and paved is not None:
                profiles.extend(
                    (mouth, width, crossing.span, paved)
                    for bank in mouths
                    for mouth in bank
                )
            contacts_at_both_ends |= all(openings)
            if any(openings):
                gates = [edge for bank in openings for edge in bank]
                contacts.extend(gates)
                if mode == "road":
                    paving.append(approach_pavement(route, endpoints[mode], width))
                else:
                    course = route_with_banks(route, endpoints[mode])
                    landing_zone = shapely.union_all(gates).buffer(BANK_SHOULDER_M)
                    sidewalks.append(
                        route_area(course, width).intersection(landing_zone)
                    )
        if crossing.inferred_carriageway:
            contacts = [rim.intersection(crossing.pavement.buffer(2e-6))]
        contacts = shapely.union_all(contacts)
        edges.append((rim if contacts.is_empty else contacts, crossing.span))
        selected = None if contacts_at_both_ends or contacts.is_empty else contacts
        reach = BANK_SHOULDER_M if id(crossing) in compact else APPROACH_REACH
        cores.append((crossing, approach_core(crossing, selected, reach=reach)))
    return (
        edges,
        shapely.union_all(paving),
        shapely.union_all(sidewalks),
        cores,
        profiles,
    )


def bank_walk_openings(features, decks, junctions, joined, *, topology=None):
    if not joined:
        return decks
    endpoints, routes = topology if topology is not None else bridge_routes(features)
    dry = shapely.union_all([patch.footprint for patch in junctions]).buffer(2e-6)
    result = []
    for deck in decks:
        openings = []
        if id(deck.span) in joined:
            rim = deck.footprint.boundary.intersection(dry)
            path_areas = deck.path_areas
            for way, mode, width in crossing_routes(deck, endpoints, routes):
                if mode != "pedestrian":
                    continue
                if path_areas:
                    openings.extend(
                        edge.intersection(dry)
                        for bank in route_bank_edges(deck, way, width, endpoints[mode])
                        for edge in bank
                    )
                    continue
                for end in (way.coords[0], way.coords[-1]):
                    for leg in endpoints[mode][end]:
                        leg = shapely.reverse(leg) if leg.coords[-1] == end else leg
                        openings.extend(_bank_openings(leg, deck.footprint, rim, width))
        result.append(
            replace(
                deck, bank_contact=shapely.union_all([deck.bank_contact, *openings])
            )
            if openings
            else deck
        )
    return result


def approach_core(crossing, contacts=None, *, reach=APPROACH_REACH):
    span = crossing.span
    axis = crossing.axis
    width = crossing.footprint.area / (span.length if axis is None else axis.length)
    trapezoid = np.array(
        [
            [-4, -0.8 * width],
            [reach, -width],
            [reach, width],
            [-4, 0.8 * width],
        ]
    )
    pieces = []
    nearby = (True, True)
    if contacts is not None:
        stations = (shapely.get_coordinates(contacts) - span.origin) @ span.direction
        nearby = (
            np.any(stations < span.length / 2),
            np.any(stations >= span.length / 2),
        )
    if axis is None:
        ends = (span.origin, span.origin + span.length * span.direction)
        directions = (-span.direction, span.direction)
    else:
        course = np.asarray(axis.coords)
        ends = course[[0, -1]]
        directions = ends - course[[1, -2]]
        directions /= np.linalg.norm(directions, axis=1)[:, None]
    for end, direction, keep in zip(ends, directions, nearby, strict=True):
        if not keep:
            continue
        lateral = direction[[1, 0]] * [1, -1]
        pieces.append(shapely.Polygon(end + trapezoid @ [direction, lateral]))
    return shapely.union_all(pieces)


def patch_mesh(footprint, terrain, lattice, spacing, *, breaks=()):
    minimum, maximum = np.asarray(footprint.bounds).reshape(2, 2)
    first = np.floor((minimum - lattice) / spacing).astype(int)
    last = np.ceil((maximum - lattice) / spacing).astype(int)
    east, north = (
        start + spacing * np.arange(lo, hi + 1)
        for start, lo, hi in zip(lattice, first, last, strict=True)
    )
    return _patch_on_grid(footprint, terrain, east, north, breaks)


def _bank_stations(axis):
    # Subdivide actual terrain cells so overlapping windows share the same knots.
    stations = np.empty(2 * len(axis) - 1)
    stations[::2] = axis
    stations[1::2] = (axis[:-1] + axis[1:]) / 2
    return stations


def _patch_on_grid(footprint, terrain, east, north, breaks):
    # The planar cuts determine the final terrain sample positions.
    vertices, quads, _ = corridor_lattice(
        east, north, footprint, lambda xy: np.zeros(len(xy))
    )
    parts = partition_ground(
        vertices,
        quads,
        np.zeros(len(quads), dtype=int),
        {0: "outside", 1: "head"},
        {1: footprint},
        breaks=breaks,
    )
    # A positive-area remnant can lose every cell during clipping.
    heads = [v[f, :2] for name, v, f in parts if name == "head"]
    if not heads:
        return Mesh(np.empty((0, 3)), np.empty((0, 3), dtype=int))
    xy = np.concatenate(heads)
    keys = np.rint(xy.reshape(-1, 2) * PATCH_VERTEX_SCALE).astype(np.int64)
    first, indices = ordered_rows(keys)
    points = keys[first]
    faces = indices.reshape(-1, 3)
    u, v = (points[faces[:, 1:]] - points[faces[:, :1]]).transpose(1, 0, 2)
    faces = faces[u[:, 0] * v[:, 1] != u[:, 1] * v[:, 0]]
    points, faces = compact_mesh(points, faces, copy=False)
    xy = points / PATCH_VERTEX_SCALE
    return Mesh(np.c_[xy, terrain(xy)], faces)


def _bank_grade_change(mesh, footprint, profiles):
    rows, bias = [], []
    index = None
    for mouth, width, span, paved in profiles:
        if not footprint.dwithin(mouth.edge, TOLERANCE_M):
            continue
        if index is None:
            index = surface_index(mesh)
        for matrix, fixed in fixed_join_curvature(
            mouth.course,
            mouth.edge,
            mouth.contact,
            width,
            mesh,
            span.height,
            paved.covers,
            index=index,
        ):
            rows.append(matrix)
            bias.append(fixed)
    if rows:
        matrix = vstack(rows, format="csc")
        fixed = np.concatenate(bias)
        return (
            vstack((matrix, -matrix), format="csc"),
            np.r_[GRADE_CHANGE_PER_M - fixed, GRADE_CHANGE_PER_M + fixed],
        )
    return None


@dataclass(frozen=True)
class LandingZone:
    footprint: shapely.Geometry
    approach: shapely.LineString | None
    carry: bool = False


def landing_constraints(mesh, triangles, edges):
    """Bound lateral slope on every face meeting a covered walk seam."""
    areas, axes, limits = [], [], []
    for edge in edges:
        if isinstance(edge, LandingZone):
            if edge.approach is None:
                areas.extend([edge.footprint] * 2)
                axes.extend(np.eye(2))
                limits.extend([0.0001] * 2)
                continue
            axis = np.subtract(*edge.approach.coords)[::-1] * [-1, 1]
            areas.append(edge.footprint)
        elif edge.length:
            axis = np.subtract(edge.coords[-1], edge.coords[0])
            areas.append(edge)
        else:
            continue
        axes.append(axis / np.linalg.norm(axis))
        limits.append(LANDING_CROSSFALL)
    if not areas:
        return None
    owner, face = shapely.STRtree(triangles).query(areas, "intersects")
    if not len(face):
        return None
    axes = np.array(axes)
    faces = mesh.triangles[face]
    weights = _gradient_weights(mesh.vertices[:, :2], faces)
    rows = np.einsum("fi,fij->fj", axes[owner], weights)
    slopes = coo_matrix(
        (rows.ravel(), (np.repeat(np.arange(len(face)), 3), faces.ravel())),
        shape=(len(face), len(mesh.vertices)),
    )
    return vstack((slopes, -slopes), format="csc"), np.tile(np.array(limits)[owner], 2)


def graded_patch(
    mesh,
    footprint,
    exterior,
    core,
    bank_edges,
    road,
    track,
    carried_track,
    shoulder,
    walkways,
    profiles,
    track_lines=(),
    walk_edges=(),
):
    xy = mesh.vertices[:, :2]
    points = shapely.points(xy)
    border = shapely.dwithin(points, exterior, 2e-6)
    pins = {i: float(mesh.vertices[i, 2]) for i in np.flatnonzero(border)}
    for edge, span in bank_edges:
        if not footprint.intersects(edge.buffer(2e-6)):
            continue
        contact = np.flatnonzero(shapely.dwithin(points, edge, 2e-6))
        pins.update(zip(contact, span.height(xy[contact]), strict=True))
    if len(pins) == np.count_nonzero(border):
        return None
    triangles = shapely.polygons(xy[mesh.triangles])
    limits = np.full(len(triangles), 0.55)
    # Each footprint serves the whole patch. GEOS uses the prepared
    # segment index of the first operand for the repeated tests.
    for area in (road, walkways, track, carried_track):
        shapely.prepare(area)
    road_faces = shapely.intersects(road, triangles)
    limits[road_faces] = 0.085
    walk_faces = shapely.intersects(walkways, triangles)
    limits[walk_faces] = 0.08
    track_faces = shapely.intersects(track, triangles)
    limits[track_faces] = 0.065
    carried_faces = shapely.intersects(carried_track, triangles)
    limits[carried_faces] = TRAM_GRADE_LIMIT
    blend = np.clip(
        shapely.distance(shapely.centroid(triangles), core) / shoulder, 0, 1
    )
    blend[walk_faces | carried_faces] = 0
    limits += (0.9 - limits) * blend
    bare_shoulder = (blend > 0) & ~(road_faces | walk_faces | track_faces)
    if bare_shoulder.any():
        prior = _face_gradients(xy, mesh.triangles[bare_shoulder], mesh.vertices[:, 2])
        limits[bare_shoulder] = np.maximum(
            limits[bare_shoulder], np.linalg.norm(prior, axis=1)
        )
    frames = np.eye(2)[None] / limits[:, None, None]
    grade_change = _bank_grade_change(mesh, footprint, profiles)
    # Keep a distant terrain outlier from shifting the entire approach.
    solve = partial(fit_surface_heights, mesh, frames, fixed=pins, area_weighted=True)
    rails = curvature = None
    if track_lines and track_faces.any():
        from .tram_grades import track_curvature, track_gradients

        index = shapely.STRtree(triangles)
        _, slopes = track_gradients(mesh, index, track_lines)
        if slopes is not None:
            curvature = track_curvature(mesh, index, footprint, track_lines)
            bounds = np.maximum(1, abs(slopes @ mesh.vertices[:, 2]))
            rails = vstack((slopes, -slopes), format="csc"), np.tile(bounds, 2)
    ceiling = grade_change if rails is None else rails
    if rails is not None and grade_change is not None:
        ceiling = (
            vstack((rails[0], grade_change[0]), format="csc"),
            np.r_[rails[1], grade_change[1]],
        )
    landings = [landing_constraints(mesh, triangles, walk_edges)]
    if any(isinstance(item, LandingZone) for item in walk_edges):
        # A failed stair landing must not cost the adjoining covered walk
        # its original crossfall constraint.
        seams = [item for item in walk_edges if not isinstance(item, LandingZone)]
        landings.append(landing_constraints(mesh, triangles, seams))

    def fit(ceiling):
        # Preserve the existing bridge and rail constraints if a landing
        # cannot be flattened on this mesh.
        for landing in landings:
            if landing is None:
                continue
            combined = (
                landing
                if ceiling is None
                else (
                    vstack((ceiling[0], landing[0]), format="csc"),
                    np.r_[ceiling[1], landing[1]],
                )
            )
            candidate = solve(ceiling=combined)
            if candidate.mesh is not None:
                return candidate
        return solve(ceiling=ceiling)

    if curvature is not None:
        smooth = (
            vstack((ceiling[0], curvature, -curvature), format="csc"),
            np.r_[ceiling[1], np.full(2 * curvature.shape[0], GRADE_CHANGE_PER_M)],
        )
        result = fit(ceiling=smooth)
        if result.mesh is not None:
            return result.mesh
    result = fit(ceiling=ceiling)
    if result.mesh is None and grade_change is not None:
        result = fit(ceiling=rails)
    return result.mesh


def bank_components(pieces, bank_edges):
    index = shapely.STRtree([edge for edge, _ in bank_edges])
    banks, decks = index.query(pieces, predicate="dwithin", distance=TOLERANCE_M)
    size = len(pieces) + len(bank_edges)
    links = coo_matrix(
        (np.ones(len(banks), dtype=bool), (banks, len(pieces) + decks)),
        shape=(size, size),
    )
    _, labels = connected_components(links, directed=False)
    return labels[: len(pieces)], labels[len(pieces) :]


def _walk_bank_contacts(crossing, dry, endpoints, routes):
    def open_mouth(mouth):
        point = shapely.Point(mouth.contact)
        for part in shapely.get_parts(mouth.edge.intersection(dry)):
            if part.geom_type != "LineString" or not part.dwithin(point, TOLERANCE_M):
                continue
            station = part.project(point)
            if min(station, part.length - station) >= PASSAGE_WIDTH_M / 2:
                return True
        return False

    for route, mode, width in crossing_routes(crossing, endpoints, routes):
        if mode == "pedestrian":
            banks = _bank_mouths(crossing, route, width, endpoints[mode])
            if all(any(map(open_mouth, bank)) for bank in banks):
                return True
    return False


def _road_bank_contacts(crossing, dry, endpoints, routes):
    for route, mode, width in crossing_routes(crossing, endpoints, routes):
        if mode == "road" and all(
            any(dry.intersects(edge) for edge in bank)
            for bank in route_bank_edges(crossing, route, width, endpoints[mode])
        ):
            return True
    return False


def bridge_junctions(
    features,
    crossings,
    domain,
    water,
    roads,
    vertices,
    terrain,
    *,
    crop=None,
    walk_edges=(),
    topology=None,
):
    if topology is None:
        topology = bridge_routes(features)
    served = [
        crossing
        for crossing in crossings
        if any(crossing_routes(crossing, *topology, partial_roads=True))
    ]
    if not served:
        return [], []
    barriers = shapely.union_all([water, *(c.footprint for c in crossings)])
    trams = [(c, line) for c, line, _ in water_tram_links(features, served)]
    tracks = [
        geom
        for name, geom, tags in features
        if name == "transportation"
        and tags.get("subclass") == "tram"
        and not tags.get("brunnel")
    ] + [route for _, route in trams]
    track = shapely.union_all(
        [route_area(line, TRAM_BED_WIDTH_M).intersection(domain) for line in tracks]
    )
    track_lines = [
        part for part in shapely.get_parts(tracks) if part.geom_type == "LineString"
    ]
    # Curving rails can leave the straight bank trapezoid before reaching grade.
    carried_track = shapely.union_all(
        [
            route_area(
                route.intersection(deck.footprint.buffer(APPROACH_REACH)),
                TRAM_BED_WIDTH_M,
            )
            for deck, route in trams
        ]
    )

    def fit(compact):
        constraints = bank_constraints(served, *topology, roads, trams, compact)
        return _fit_banks(
            constraints,
            domain,
            barriers,
            roads,
            vertices,
            terrain,
            crop,
            (track, track_lines, carried_track),
            served,
            topology,
            compact,
            walk_edges,
        )

    patches, spans = fit(set())
    joined = {id(span) for span in spans}
    # A long projection beyond a footbridge landing can reach an unrelated
    # hillside. Retry its immediate banks under the same slope constraints.
    compact = {
        id(deck)
        for deck in served
        if deck.follows_path and deck.pavement.is_empty and id(deck.span) not in joined
    }
    if compact:
        candidate, recovered = fit(compact)
        if joined < {id(span) for span in recovered}:
            return candidate, recovered
    return patches, spans


def _fit_banks(
    constraints,
    domain,
    barriers,
    roads,
    vertices,
    terrain,
    crop,
    tracks,
    served,
    topology,
    compact,
    walk_edges,
):
    bank_edges, carriageway, sidewalks, cores, profiles = constraints
    track, track_lines, carried_track = tracks
    endpoints, routes = topology
    core = shapely.union_all([sidewalks, carried_track, *(shape for _, shape in cores)])
    corridors = [
        zone.footprint
        for zone in walk_edges
        if isinstance(zone, LandingZone) and zone.carry
    ]
    if corridors:
        core = shapely.union_all([core, *corridors])
    pedestrian_core = shapely.union_all(
        [shape for crossing, shape in cores if crossing.pavement.is_empty]
    )
    shoulder = BANK_SHOULDER_M
    # Carry paved paths through the junction and reserve the outer shoulder
    # for returning to the fixed terrain at the edge of the bank patch.
    walk_zone = core.buffer(shoulder / 2, quad_segs=2)
    pedestrian = shapely.union_all(
        [sidewalks, *corridors]
        + [
            shape.intersection(
                walk_zone if name in {"sidewalk", "paving"} else pedestrian_core
            )
            for name, shape in roads.items()
            if name != "road"
        ]
    )
    east, north = map(_bank_stations, axes(vertices))
    grading = core.buffer(shoulder, quad_segs=2)
    # Regional terrain takes the fitted bank heights at the crop boundary.
    # A missing outer grid must not pin a strip of raw DEM across the approach.
    limit = domain if crop is not None else domain.buffer(-1)
    outline = grading.intersection(limit)
    exterior = grading.boundary if crop is not None else outline.boundary
    pieces = [
        piece
        for piece in shapely.get_parts(outline.difference(barriers, grid_size=1e-6))
        if piece.geom_type == "Polygon" and piece.intersects(core)
    ]
    banks, decks = bank_components(pieces, bank_edges)
    groups = set(decks)
    failed = set()
    products = []
    for piece, group in zip(pieces, banks, strict=True):
        if group not in groups or group in failed:
            continue
        breaks = [edge for edge, _ in bank_edges if piece.intersects(edge.buffer(2e-6))]
        # Clip rounding can leave a contact endpoint just off its bank edge.
        nodes = shapely.MultiPoint(shapely.get_coordinates(breaks))
        bank = shapely.snap(piece, nodes, 2e-6)
        mesh = _patch_on_grid(bank, terrain, east, north, breaks)
        solved = graded_patch(
            mesh,
            piece,
            exterior,
            core,
            bank_edges,
            carriageway,
            track,
            carried_track,
            shoulder,
            pedestrian,
            profiles,
            track_lines,
            walk_edges,
        )
        if solved is None:
            failed.add(group)
        else:
            products.append((group, BridgeJunction(piece, solved)))
    accepted = {group for group, _ in products} - failed
    bank_patches = [product for group, product in products if group in accepted]
    need_contacts = bool(compact) or any(c.inferred_carriageway for c in served)
    dry = (
        shapely.union_all([patch.footprint for patch in bank_patches]).buffer(2e-6)
        if need_contacts
        else None
    )
    return (
        bank_patches,
        [
            c.span
            for c, group in zip(served, decks, strict=True)
            if group in accepted
            and (id(c) not in compact or _walk_bank_contacts(c, dry, endpoints, routes))
            and (
                not c.inferred_carriageway
                or _road_bank_contacts(c, dry, endpoints, routes)
            )
        ],
    )
