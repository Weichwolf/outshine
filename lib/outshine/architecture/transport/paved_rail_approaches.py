"""Continue light-rail deck approaches through mapped surface crossings."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import (
    at_grade_width,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import context_terrain

from .bridge_junctions import patch_mesh
from .bridge_passages import route_sections
from .elevated_rail import track_centreline
from .passage_pavement import profile_triangles
from .paved_rail_profile import fit_paved_rail_profile
from .rail_approaches import (
    RAIL_CONTACT_TOLERANCE_M,
    RailFormation,
    _light_rail_curve,
    rail_neighbors,
)
from .rail_hardware import RAIL_SECTION_HEIGHT, build_rail_hardware
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .route_tiles import geography
from .tram_rails import FLANGEWAY_WIDTH_M, RAIL_HEAD_WIDTH_M, track_strips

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
):
    course = _light_rail_curve(substring(guide, 0, stop), BALLAST_WIDTH)
    if (
        course is None
        or (layout := route_sections(course, BALLAST_WIDTH, keep_knots=False)) is None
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
    clear = contact_axis.buffer(PAVEMENT_TIE_REACH_M).difference(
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


def _continue_course(first, guide, paved, vertices, outside, protected, recipe):
    tip = first.formation.centreline[-1]
    start = guide.project(shapely.Point(tip))
    end = min(guide.length - 6, start + 2 * POST_CROSSING_REACH_M)
    if end <= start:
        return first
    contacts = _transverse_contacts(guide, paved, start, end)
    if not len(contacts):
        return first
    cut = contacts[0] + POST_CROSSING_REACH_M
    following = contacts[contacts > cut]
    contacts = contacts[contacts <= cut]
    stop = min(end, contacts[-1] + POST_CROSSING_REACH_M)
    if len(following):
        stop = min(stop, following[0] - NEXT_CONTACT_GAP_M)
    if stop <= contacts[-1] + CONTACT_HALF_LENGTH_M:
        return first
    lead = substring(guide, start, end)
    scope = lead.buffer(PAVEMENT_TIE_REACH_M)
    roads, paths, aliases, _ = _pavement_masks(paved, guide, scope)
    before, edge = first.formation.surface.mesh.vertices[-4:].reshape(2, 2, 3)
    delta = (edge - before).mean(axis=0)
    seat = RailApproachSeat(
        edge[:, 2].mean(), delta[2] / np.linalg.norm(delta[:2]), edge[:, :2]
    )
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
        )
        if extension is not None:
            return _append_course(first, extension)
    return first


def _has_rail_hardware(candidate, track, end, approaches, elevation, recipe):
    start_fit = candidate.formation if end == 0 else approaches.get((track, 0))
    end_fit = candidate.formation if end == -1 else approaches.get((track, -1))
    hardware, _ = build_rail_hardware(
        track_centreline(track, start_fit, end_fit), elevation, recipe
    )
    return hardware is not None


def plan_paved_rail_approaches(source, decks, approaches, paved, vertices, blocked):
    graph = getattr(source, "transport_graph", None)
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
    neighbours, _ = rail_neighbors(source.features, mode="light_rail")
    structures = shapely.STRtree(
        [shape for name, shape, _ in source.features if name in {"building", "water"}]
    )
    outside = getattr(source, "covered_height", source.height)
    result = {}
    occupied_sites = shapely.Polygon()
    for deck in decks:
        if deck.mode != "light_rail":
            continue
        occupied = blocked.union(
            shapely.union_all([other.footprint for other in decks if other is not deck])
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
                protected = shapely.union_all(
                    [
                        occupied,
                        occupied_sites,
                        *shapely.make_valid(
                            structures.geometries[
                                structures.query(
                                    substring(
                                        guide,
                                        0,
                                        min(
                                            guide.length,
                                            stop + 2 * POST_CROSSING_REACH_M,
                                        ),
                                    ).buffer(PAVEMENT_TIE_REACH_M),
                                    "intersects",
                                )
                            ]
                        ),
                    ]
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
                    candidates = (
                        (joined,) if continued is joined else (continued, joined)
                    )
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
