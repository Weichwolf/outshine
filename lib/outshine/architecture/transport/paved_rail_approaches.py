"""Continue light-rail deck approaches through mapped surface crossings."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.route_sections import profile_triangles, route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import (
    at_grade_width,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import context_terrain

from .bridge_junctions import patch_mesh
from .elevated_rail import track_centreline
from .passage_pavement import triangle_weights
from .paved_rail_profile import (
    MAXIMUM_WALK_GRADE,
    PAVEMENT_EDGE_BLEND_M,
    fit_paved_rail_profile,
)
from .rail_approaches import _light_rail_curve, rail_neighbors
from .rail_formation import RailFormation
from .rail_hardware import RAIL_SECTION_HEIGHT, build_rail_hardware
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    RAIL_BORE_CLEARANCE_M,
    RAIL_CONTACT_TOLERANCE_M,
)
from .rail_plaza_tracks import pedestrian_plazas
from .rail_tunnels import _deck_aligned_approach
from .route_tiles import geography
from .tram_rails import (
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_WIDTH_M,
    track_strips,
)

CONTACT_HALF_LENGTH_M = 10.0
PAVEMENT_TIE_REACH_M = 42.0
POST_CROSSING_REACH_M = 80.0
NEXT_CONTACT_GAP_M = 12.0
PAVEMENT_GRID_M = 1.8
MAXIMUM_APPROACH_CUT_M = 1.3
FOUNDATION_MARGIN_M = 0.05
MAXIMUM_CROSSING_TANGENT_DOT = np.sqrt(3) / 2


@dataclass(frozen=True, slots=True)
class PavedRailApproach:
    formation: RailFormation
    earthwork: RailFormation
    terrain_patch: Mesh
    footprint: shapely.Geometry
    grooves: shapely.Geometry


@dataclass(frozen=True, slots=True)
class RailApproachSeat:
    elevation: float
    grade: float = 0.0
    edge: np.ndarray | None = None


def _pavement_masks(paved, guide, scope):
    roads, paths, aliases, public = [], [], [], []
    trace = guide.buffer(0.05)
    for shape, tags in paved:
        width = at_grade_width(tags)
        if width is None or not shape.intersects(scope):
            continue
        local = shape.intersection(scope)
        closed = tags.get("motor_vehicle", tags.get("access")) == "no"
        if tags.get("class") == "service" and closed:
            matched = shapely.union_all(
                [
                    part
                    for part in shapely.get_parts(local.intersection(trace))
                    if part.geom_type == "LineString" and part.length >= BALLAST_WIDTH
                ]
            )
            aliases.append(route_area(matched, width))
            local = local.difference(matched)
        mask = route_area(local, width).intersection(scope)
        if tags.get("class") == "path":
            paths.append(mask)
            continue
        roads.append(mask)
        if not closed:
            public.append(mask)
    return tuple(shapely.union_all(group) for group in (roads, paths, aliases, public))


def _pavement_patch(area, zone, sections, roads, paths, height, origin, terrain, quads):
    triangles = profile_triangles(len(sections), width=2)
    edges = shapely.linestrings(sections.reshape(-1, 2)[triangles[:, [0, 1, 2, 0]]])
    seam = area.boundary.buffer(PAVEMENT_GRID_M / 8)
    cells = shapely.polygons(terrain[terrain_triangles(quads), :2])
    native = shapely.boundary(cells[shapely.intersects(cells, seam)])
    return patch_mesh(
        area,
        height,
        origin,
        PAVEMENT_GRID_M,
        breaks=(
            zone.boundary,
            roads.boundary.intersection(area),
            paths.boundary.intersection(area),
            shapely.union_all(shapely.intersection(native, seam)),
            *edges[shapely.intersects(edges, zone)],
        ),
    )


def _seated_sections(course, edge, recipe):
    layout = route_sections(course, BALLAST_WIDTH, keep_knots=False)
    if layout is None or edge is None:
        return layout
    if np.linalg.norm(layout[1][0] - edge, axis=1).max() <= RAIL_CONTACT_TOLERANCE_M:
        return layout
    side = edge[0] - edge[1]
    tangent = np.array([-side[1], side[0]]) / np.linalg.norm(side)
    axis = np.asarray(course.coords).copy()
    axis[0] = edge.mean(axis=0)
    reverse = _deck_aligned_approach(shapely.LineString(axis[::-1]), -tangent)
    if reverse is None:
        return None
    aligned = shapely.reverse(reverse)
    straight = min(
        shapely.LineString(aligned.coords[:2]).length, recipe.sleeper_width_m
    )
    return route_sections(
        aligned, BALLAST_WIDTH, keep_knots=False, fixed_stations=(straight,)
    )


def _clears_overhead_decks(mesh, footprint, decks):
    nearby = [
        deck for deck in decks if footprint.intersection(deck.footprint).area > 1e-6
    ]
    if not nearby:
        return True
    triangles = mesh.vertices[mesh.triangles]
    index = shapely.STRtree(shapely.polygons(triangles[:, :, :2]))
    for deck in nearby:
        selected = index.query(deck.footprint, "intersects")
        xy, owners = shapely.get_coordinates(
            shapely.intersection(index.geometries[selected], deck.footprint),
            return_index=True,
        )
        lower = triangles[selected[owners]]
        weights = triangle_weights(lower[:, :, :2], xy)
        elevation = np.sum(weights * lower[:, :, 2], axis=1)
        clearance = deck.soffit(xy) - elevation
        if not np.isfinite(clearance).all() or np.any(
            clearance < RAIL_BORE_CLEARANCE_M
        ):
            return False
    return True


def _fit_course(
    guide,
    contacts,
    stop,
    seat,
    vertices,
    outside,
    protected,
    roads,
    paths,
    aliases,
    recipe,
    reserved_apron=None,
    plazas=None,
    apron_reach=PAVEMENT_TIE_REACH_M,
    overhead=(),
):
    course = _light_rail_curve(substring(guide, 0, stop), BALLAST_WIDTH)
    if (
        course is None
        or (layout := _seated_sections(course, seat.edge, recipe)) is None
    ):
        return None
    station, sections, _, footprint = layout
    if seat.edge is not None:
        if (
            np.linalg.norm(sections[0] - seat.edge, axis=1).max()
            > RAIL_CONTACT_TOLERANCE_M
        ):
            return None
        sections[0] = seat.edge
        footprint = shapely.union_all(
            shapely.polygons(
                np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
            )
        )
    if footprint.intersection(protected).area > 1e-6:
        return None
    centre = sections.mean(axis=1)
    axis = shapely.LineString(centre)
    contact_axis = substring(
        guide, contacts[0] - CONTACT_HALF_LENGTH_M, contacts[-1] + CONTACT_HALF_LENGTH_M
    )
    if reserved_apron is not None:
        protected = protected.union(reserved_apron)
    clear = contact_axis.buffer(apron_reach).difference(
        protected.buffer(FOUNDATION_MARGIN_M)
    )
    pavement = roads.union(paths)
    half = recipe.gauge_m / 2 + RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M
    zone = axis.buffer(half).intersection(pavement).intersection(contact_axis.buffer(5))
    if zone.area < 1e-6:
        return None
    area = next(
        (
            part
            for part in shapely.get_parts(clear)
            if part.geom_type == "Polygon" and part.covers(zone)
        ),
        None,
    )
    if area is None:
        return None
    scope = area.union(footprint).buffer(BALLAST_WIDTH)
    terrain, quads, height = context_terrain(
        scope, vertices, outside, BALLAST_WIDTH / 2
    )
    if not np.isfinite(terrain).all():
        return None
    ground = height(centre)
    end_xy = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [station[-1] - 6, station[-1]])
    )
    end_ground = height(end_xy)
    if not np.isfinite(ground).all() or not np.isfinite(end_ground).all():
        return None
    rise = recipe.sleeper_height_m + RAIL_SECTION_HEIGHT
    prior = ground + BALLAST_DEPTH + rise
    if plazas is not None:
        embedded = shapely.intersects(plazas, shapely.points(centre))
        prior[embedded] = ground[embedded] + RAIL_HEAD_RISE_M
    requested = np.where(
        guide.project(shapely.points(centre)) < contacts[0] - CONTACT_HALF_LENGTH_M,
        prior - MAXIMUM_APPROACH_CUT_M,
        -np.inf,
    )
    stop_grade = (end_ground[1] - end_ground[0]) / 6
    ends = (
        seat.elevation + rise,
        seat.elevation + rise + seat.grade * station[1],
        prior[-1] - stop_grade * (station[-1] - station[-2]),
        prior[-1],
    )
    patch = _pavement_patch(
        area,
        zone,
        sections,
        roads,
        paths,
        height,
        guide.interpolate(contacts[0]).coords[0],
        terrain,
        quads,
    )
    fit = fit_paved_rail_profile(
        station, sections, prior, ends, requested, patch, area, zone, roads, paths
    )
    if fit is None:
        return None
    heads, patch = fit
    mesh = Mesh(
        np.c_[sections.reshape(-1, 2), np.repeat(heads - rise, 2)],
        profile_triangles(len(station), width=2)[:, ::-1],
    )
    if overhead and not _clears_overhead_decks(mesh, footprint, overhead):
        return None
    formation = RailFormation(
        footprint,
        centre,
        SurfaceSampler(mesh, xy_tolerance_m=4e-6),
        open_ends=tuple(shapely.linestrings(sections[[0, -1]])),
        gauge_m=recipe.gauge_m,
        replaced_road=footprint.intersection(aliases).difference(pavement),
    )
    shared = footprint.intersection(pavement).intersection(contact_axis.buffer(5))
    grooves = shapely.union_all(
        track_strips(
            [axis], (recipe.gauge_m - FLANGEWAY_WIDTH_M) / 2, FLANGEWAY_WIDTH_M
        )
    ).intersection(zone)
    return PavedRailApproach(
        formation,
        replace(formation, footprint=footprint.difference(shared)),
        patch,
        area,
        grooves,
    )


def _line_tangent(axis, distance):
    xy = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, distance + np.array([-1.0, 1.0]))
    )
    return xy[1] - xy[0]


def _transverse_contacts(guide, paved, start, stop):
    local = substring(guide, start, stop)
    stations = set()
    for geometry, tags in paved:
        width = at_grade_width(tags)
        if (
            width is None
            or tags.get("subclass") == "steps"
            or tags.get("motor_vehicle", tags.get("access")) == "no"
            or not geometry.intersects(local)
        ):
            continue
        for way in shapely.get_parts(geometry):
            if way.geom_type != "LineString":
                continue
            for point in shapely.get_parts(local.intersection(way)):
                if point.geom_type != "Point" or point.is_empty:
                    continue
                at = way.project(point)
                if min(at, way.length - at) < width / 2:
                    continue
                along = guide.project(point)
                a = _line_tangent(guide, along)
                b = _line_tangent(way, at)
                norm = np.linalg.norm(a) * np.linalg.norm(b)
                if norm > 0 and abs(a @ b) < MAXIMUM_CROSSING_TANGENT_DOT * norm:
                    stations.add(along)
    return np.sort(list(stations))


def _append_course(first, last):
    a = first.formation.surface.mesh
    b = last.formation.surface.mesh
    footprint = first.formation.footprint.union(last.formation.footprint)
    mesh = Mesh(
        np.vstack((a.vertices, b.vertices[2:])),
        np.vstack((a.triangles, b.triangles + len(a.vertices) - 2)),
    )
    formation = replace(
        first.formation,
        footprint=footprint,
        centreline=np.vstack(
            (first.formation.centreline, last.formation.centreline[1:])
        ),
        surface=SurfaceSampler(mesh, xy_tolerance_m=4e-6),
        open_ends=(first.formation.open_ends[0], last.formation.open_ends[-1]),
        replaced_road=first.formation.replaced_road.union(last.formation.replaced_road),
    )
    a, b = first.terrain_patch, last.terrain_patch
    return PavedRailApproach(
        formation,
        replace(
            formation,
            footprint=first.earthwork.footprint.union(last.earthwork.footprint),
        ),
        Mesh(
            np.vstack((a.vertices, b.vertices)),
            np.vstack((a.triangles, b.triangles + len(a.vertices))),
        ),
        first.footprint.union(last.footprint),
        first.grooves.union(last.grooves),
    )


def _end_seat(approach):
    before, edge = approach.formation.surface.mesh.vertices[-4:].reshape(2, 2, 3)
    delta = (edge - before).mean(axis=0)
    return RailApproachSeat(
        edge[:, 2].mean(), delta[2] / np.linalg.norm(delta[:2]), edge[:, :2]
    )


def _crossing_extent(guide, paved, start, end):
    if end <= start:
        return None
    contacts = _transverse_contacts(guide, paved, start, end)
    if not len(contacts):
        return None
    cut = contacts[0] + POST_CROSSING_REACH_M
    following = contacts[contacts > cut]
    contacts = contacts[contacts <= cut]
    stop = min(end, contacts[-1] + POST_CROSSING_REACH_M)
    if len(following):
        stop = min(stop, following[0] - NEXT_CONTACT_GAP_M)
    return (contacts, stop) if stop > contacts[-1] + CONTACT_HALF_LENGTH_M else None


def _continue_course(
    first,
    guide,
    paved,
    vertices,
    outside,
    protected,
    recipe,
    *,
    after_plaza=None,
    overhead=(),
):
    start = guide.project(shapely.Point(first.formation.centreline[-1]))
    end = guide.length - 6
    if after_plaza is None:
        end = min(end, start + 2 * POST_CROSSING_REACH_M)
    crossing = _crossing_extent(guide, paved, start, end)
    if crossing is None:
        return first
    contacts, stop = crossing
    if after_plaza is not None:
        end = min(end, stop + CONTACT_HALF_LENGTH_M)
    lead = substring(guide, start, end)
    scope = lead.buffer(PAVEMENT_TIE_REACH_M)
    if after_plaza is not None:
        protected = _site_protection(after_plaza, scope, protected)
    roads, paths, aliases, _ = _pavement_masks(paved, guide, scope)
    seat = _end_seat(first)
    for trial in (stop, stop - 5, stop - 10):
        if trial <= contacts[-1] + CONTACT_HALF_LENGTH_M:
            break
        extension = _fit_course(
            lead,
            contacts - start,
            trial - start,
            seat,
            vertices,
            outside,
            protected,
            roads,
            paths,
            aliases,
            recipe,
            reserved_apron=first.footprint,
            overhead=overhead,
        )
        if extension is not None:
            return _append_course(first, extension)
    return first


def _plaza_span(guide, paved, start):
    tail = substring(guide, start, guide.length)
    plazas = pedestrian_plazas(
        (shape, tags) for shape, tags in paved if shape.intersects(tail)
    )
    spans = []
    for part in shapely.get_parts(tail.intersection(plazas)):
        if part.geom_type == "LineString" and part.length >= 2 * CONTACT_HALF_LENGTH_M:
            a, b = sorted(
                guide.project(shapely.points([part.coords[0], part.coords[-1]]))
            )
            if start <= a <= start + POST_CROSSING_REACH_M:
                spans.append((a, b))
    return (min(spans), plazas) if spans else None


def _site_protection(structures, scope, occupied):
    hits = structures.query(scope, "intersects")
    return occupied.union(
        shapely.union_all(shapely.make_valid(structures.geometries[hits]))
    )


def _plaza_outlet(guide, paved, plaza_end):
    limit = min(guide.length - 6, plaza_end + 2 * POST_CROSSING_REACH_M)
    if limit <= plaza_end:
        return plaza_end, limit
    last = plaza_end
    for crossing in _transverse_contacts(guide, paved, plaza_end, limit):
        if crossing > last + NEXT_CONTACT_GAP_M + CONTACT_HALF_LENGTH_M:
            break
        tie = crossing - CONTACT_HALF_LENGTH_M
        if tie - last >= 2 * BALLAST_WIDTH:
            return last, tie
        last = crossing
    return last, min(limit, last + NEXT_CONTACT_GAP_M + CONTACT_HALF_LENGTH_M)


def _plaza_exit_seat(guide, paved, last, end):
    crossing = _crossing_extent(guide, paved, end, guide.length - 6)
    if crossing is None:
        return end
    _, stop = crossing
    if _light_rail_curve(substring(guide, end, stop), BALLAST_WIDTH) is not None:
        return end
    first = last + 2 * BALLAST_WIDTH
    knots = np.r_[0, np.cumsum(np.linalg.norm(np.diff(guide.coords, axis=0), axis=1))]
    for left, right in reversed(tuple(pairwise(knots))):
        seat = min(end, right - BALLAST_WIDTH)
        if seat <= max(first, left + BALLAST_WIDTH):
            continue
        if _light_rail_curve(substring(guide, seat, stop), BALLAST_WIDTH) is not None:
            return seat
    return end


def _continue_plaza(
    first, guide, paved, vertices, outside, occupied, structures, recipe
):
    start = guide.project(shapely.Point(first.formation.centreline[-1]))
    if start >= guide.length - 6 or (site := _plaza_span(guide, paved, start)) is None:
        return first
    (entry, plaza_end), plazas = site
    last, end = _plaza_outlet(guide, paved, plaza_end)
    end = _plaza_exit_seat(guide, paved, last, end)
    if end - last < 2 * BALLAST_WIDTH:
        return first
    lead = substring(guide, start, end)
    ballast_step = BALLAST_DEPTH + recipe.sleeper_height_m + RAIL_SECTION_HEIGHT
    reach = 2 * (PAVEMENT_EDGE_BLEND_M + ballast_step / MAXIMUM_WALK_GRADE)
    scope = lead.buffer(reach + BALLAST_WIDTH)
    roads, paths, aliases, _ = _pavement_masks(paved, guide, scope)
    extension = _fit_course(
        lead,
        (entry - start, last - start),
        end - start,
        _end_seat(first),
        vertices,
        outside,
        _site_protection(structures, scope, occupied),
        roads,
        paths,
        aliases,
        recipe,
        reserved_apron=first.footprint,
        plazas=plazas,
        apron_reach=reach,
    )
    return first if extension is None else _append_course(first, extension)


def _has_rail_hardware(candidate, track, end, approaches, elevation, recipe):
    start_fit = candidate.formation if end == 0 else approaches.get((track, 0))
    end_fit = candidate.formation if end == -1 else approaches.get((track, -1))
    hardware, _ = build_rail_hardware(
        track_centreline(track, start_fit, end_fit), elevation, recipe
    )
    return hardware is not None


def plan_paved_rail_approaches(
    source,
    decks,
    approaches,
    paved,
    vertices,
    blocked,
    *,
    features=None,
    graph=None,
    overhead=(),
    ground_blocked=None,
):
    if graph is None:
        graph = getattr(source, "transport_graph", None)
    if features is None:
        features = source.features
    if graph is None or not approaches:
        return {}
    points = [
        source.metric(*geography(item.rail.point))[0]
        for item in graph.contacts
        if item.rail.domain[0] == "light_rail"
    ]
    if not points:
        return {}
    contacts = shapely.points(points)
    neighbours, _ = rail_neighbors(features, mode="light_rail")
    structures = shapely.STRtree(
        [shape for name, shape, _ in features if name in {"building", "water"}]
    )
    outside = getattr(source, "covered_height", source.height)
    result = {}
    occupied_sites = shapely.Polygon()
    for deck in decks:
        if deck.mode != "light_rail":
            continue
        other_decks = shapely.union_all(
            [other.footprint for other in decks if other is not deck]
        )
        occupied = blocked.union(other_decks)
        open_ground = (
            occupied if ground_blocked is None else ground_blocked.union(other_decks)
        )
        for track in deck.tracks:
            for end in (0, -1):
                old = approaches.get((track, end))
                leads = neighbours.get(track.coords[end], ())
                if old is None or len(leads) != 1:
                    continue
                (guide,) = leads
                start = guide.project(shapely.Point(old.centreline[-1]))
                end_limit = min(guide.length - 6, start + 2 * POST_CROSSING_REACH_M)
                scope = substring(guide, 0, end_limit).buffer(PAVEMENT_TIE_REACH_M)
                road, walk, aliases, public = _pavement_masks(paved, guide, scope)
                hits = contacts[
                    shapely.dwithin(contacts, guide, 2e-6)
                    & shapely.intersects(public, contacts)
                ]
                stations = guide.project(hits)
                stations = np.sort(
                    stations[(stations > start) & (stations < end_limit)]
                )
                if not len(stations):
                    continue
                contact = stations[0]
                next_contact = stations[stations > contact + 2 * CONTACT_HALF_LENGTH_M]
                stop = min(end_limit, contact + POST_CROSSING_REACH_M)
                if len(next_contact):
                    stop = min(stop, next_contact[0] - NEXT_CONTACT_GAP_M)
                recipe = deck.track_recipe(track)
                reservations = occupied.union(occupied_sites)
                protected = _site_protection(
                    structures,
                    substring(
                        guide, 0, min(guide.length, stop + 2 * POST_CROSSING_REACH_M)
                    ).buffer(PAVEMENT_TIE_REACH_M),
                    reservations,
                )
                for trial in (stop, stop - 5, stop - 10):
                    if trial <= contact + CONTACT_HALF_LENGTH_M:
                        break
                    joined = _fit_course(
                        guide,
                        (contact,),
                        trial,
                        RailApproachSeat(deck.elevation + BALLAST_DEPTH),
                        vertices,
                        outside,
                        protected,
                        road,
                        walk,
                        aliases,
                        recipe,
                    )
                    if joined is None:
                        continue
                    continued = _continue_course(
                        joined,
                        guide,
                        paved,
                        vertices,
                        outside,
                        protected,
                        recipe,
                    )
                    extended = _continue_plaza(
                        continued,
                        guide,
                        paved,
                        vertices,
                        outside,
                        reservations,
                        structures,
                        recipe,
                    )
                    candidates = [extended]
                    if extended is not continued:
                        onward = _continue_course(
                            extended,
                            guide,
                            paved,
                            vertices,
                            outside,
                            open_ground.union(occupied_sites),
                            recipe,
                            after_plaza=structures,
                            overhead=overhead,
                        )
                        if onward is not extended:
                            candidates.insert(0, onward)
                    if continued is not extended:
                        candidates.append(continued)
                    if joined is not continued:
                        candidates.append(joined)
                    for candidate in candidates:
                        if _has_rail_hardware(
                            candidate,
                            track,
                            end,
                            approaches,
                            deck.elevation + BALLAST_DEPTH,
                            recipe,
                        ):
                            result[(track, end)] = candidate
                            occupied_sites = occupied_sites.union(candidate.footprint)
                            break
                    if (track, end) in result:
                        break
    return result
