"""Join a viaduct track to its mapped rail formation on land."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import split, substring

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import at_grade_width, route_area

from .bridge_passages import PROFILE_SPACING_M, route_sections
from .rail_approaches import (
    MAXIMUM_BALLAST_CUT,
    RAIL_CONTACT_TOLERANCE_M,
    RailFormation,
)
from .rail_ballast import RailBallastAnchor
from .rail_hardware import bake_rail_sleepers, build_rail_hardware
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_profiles import fit_ballast
from .route_tiles import geography
from .shared_rail import fit_anchored_ground_turnouts
from .viaduct_tracks import rail_hardware_is_supported, seat_rail_ends
from .viaducts import Viaduct

# Allow one ballast layer of additional formation cut at a viaduct approach.
MAXIMUM_LANDING_AXIS_CUT_M = MAXIMUM_BALLAST_CUT + BALLAST_DEPTH


@dataclass(frozen=True, slots=True)
class ViaductRailLanding:
    deck: Viaduct
    track: shapely.LineString
    deck_bed: shapely.Geometry
    land_bed: shapely.Geometry
    formation: RailFormation
    products: tuple
    carried: shapely.LineString
    ground: shapely.LineString
    maximum_axis_cut_m: float
    rail_axis: shapely.LineString
    sweep_bounds: shapely.Geometry


def _end_candidates(source, deck, track, extent, ports):
    exits = defaultdict(list)
    for mapped in source.viaduct_rail_courses.get(deck.outline_layer, ()):
        if mapped.recipe != track.recipe or (
            track.axis.difference(mapped.axis.buffer(RAIL_CONTACT_TOLERANCE_M)).length
            > RAIL_CONTACT_TOLERANCE_M
        ):
            continue
        axis = track.axis
        a, b = shapely.line_locate_point(
            mapped.axis, shapely.points([axis.coords[0], axis.coords[-1]])
        )
        if a > b:
            axis = axis.reverse()
        for carried, course in (
            (axis, mapped.axis),
            (axis.reverse(), mapped.axis.reverse()),
        ):
            portal = course.coords[-1]
            if (deck.outline_layer, portal) not in ports or not extent.covers(
                shapely.Point(portal)
            ):
                continue
            cap = shapely.Point(carried.coords[-1])
            tail = substring(course, course.project(cap), course.length)
            if tail.intersection(deck.footprint).length <= RAIL_CONTACT_TOLERANCE_M:
                exits[portal].append((carried, tail))
    if not exits:
        return
    ends = defaultdict(set)
    for _, course in source.surface_rail_courses:
        if course.coords[0] not in exits and course.coords[-1] not in exits:
            continue
        design = source.rail_design_for(course)
        if design is None or design.track != track.recipe:
            continue
        for axis in (course, shapely.reverse(course)):
            for carried, tail in exits.get(axis.coords[0], ()):
                previous = tail if tail.length > RAIL_CONTACT_TOLERANCE_M else carried
                incoming = np.subtract(previous.coords[-1], previous.coords[-2])
                outgoing = np.subtract(axis.coords[1], axis.coords[0])
                if incoming @ outgoing > 0:
                    ground = shapely.LineString([*tail.coords, *axis.coords[1:]])
                    if ground.is_simple:
                        ends[carried.coords[-1]].add((tail.length, carried, ground))
    for options in ends.values():
        if len(options) == 1:
            yield next(iter(options))


def _land_profile(
    deck, carried, ground, height, *, maximum_axis_cut=MAXIMUM_BALLAST_CUT
):
    split = max(0, carried.length - BALLAST_WIDTH)
    overlap = substring(carried, split, carried.length)
    lead = shapely.remove_repeated_points(
        shapely.LineString([*overlap.coords, *ground.coords]),
        tolerance=RAIL_CONTACT_TOLERANCE_M,
    )
    layout = route_sections(lead, BALLAST_WIDTH)
    if layout is None:
        return None
    stations, sections, _, footprint = layout
    xy = sections.mean(axis=1)
    prior = height(xy) + BALLAST_DEPTH
    if not np.isfinite(prior).all():
        return None
    contact = np.searchsorted(stations, overlap.length - 1e-6)
    pinned = xy[: contact + 2]
    bed = fit_ballast(
        stations,
        sections,
        prior,
        prior - maximum_axis_cut,
        fixed_stations=(
            *enumerate(deck.height(pinned) + BALLAST_DEPTH),
            (len(xy) - 1, prior[-1]),
        ),
    )
    if bed is None:
        return None
    prefix = np.asarray(substring(carried, 0, split).coords)[:-1]
    return np.vstack((prefix, xy)), xy, sections[-1], footprint, bed


def _trim_landing_profile(fit, continuation):
    axis, ground_axis, tail, ribbon, bed = fit
    start, neighbour = np.asarray(continuation.coords[:2])
    direction = neighbour - start
    direction /= np.linalg.norm(direction)
    normal = direction[::-1] * [1, -1]
    points = start + np.array([-1, 1])[:, None] * normal * BALLAST_WIDTH
    parts = split(ribbon, shapely.LineString(points)).geoms
    if len(parts) != 2:
        return None
    keep = [part for part in parts if part.covers(shapely.Point(ground_axis[0]))]
    if len(keep) != 1:
        return None
    tail = start + np.array([-1, 1])[:, None] * normal * BALLAST_WIDTH / 2
    axis_line = shapely.LineString(axis)
    ground_line = shapely.LineString(ground_axis)
    station = shapely.Point(start)
    axis = np.asarray(substring(axis_line, 0, axis_line.project(station)).coords)
    ground_axis = np.asarray(
        substring(ground_line, 0, ground_line.project(station)).coords
    )
    axis[-1] = ground_axis[-1] = start
    return axis, ground_axis, tail, keep[0], bed


def _landing_products(landings, recipe, extent):
    first = landings[0]
    deck = first.deck
    axis = first.rail_axis
    if len(landings) == 2:
        second = landings[1].rail_axis
        midpoint = first.track.interpolate(0.5, normalized=True)
        start = axis.reverse()
        left = substring(start, 0, start.project(midpoint))
        right = substring(second, second.project(midpoint), second.length)
        axis = shapely.remove_repeated_points(
            shapely.LineString(
                [*left.coords[:-1], midpoint.coords[0], *right.coords[1:]]
            ),
            tolerance=RAIL_CONTACT_TOLERANCE_M,
        )
    support = shapely.union_all(
        [area for landing in landings for area in (landing.deck_bed, landing.land_bed)]
    ).buffer(RAIL_CONTACT_TOLERANCE_M)
    clip = shapely.union_all([extent, *(landing.sweep_bounds for landing in landings)])
    axis = np.asarray(axis.coords)
    hardware, _ = build_rail_hardware(axis, 0.0, recipe)
    if not rail_hardware_is_supported(hardware, clip, support):
        seated = seat_rail_ends(axis, support, recipe)
        if seated is None:
            return None
        hardware, _ = build_rail_hardware(seated, 0.0, recipe)
        if not rail_hardware_is_supported(hardware, clip, support):
            return None
    products = []
    deck_zone = deck.footprint.buffer(RAIL_CONTACT_TOLERANCE_M)
    shapely.prepare(deck_zone)
    first_land = first.land_bed.buffer(RAIL_CONTACT_TOLERANCE_M)
    for material, mesh in (
        ("rail head", hardware.rails),
        ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
    ):
        points, faces = crop_triangles(mesh.vertices, mesh.triangles, extent.bounds)
        points = np.asarray(points).copy()
        xy = points[:, :2]
        on_deck = shapely.intersects_xy(deck_zone, *xy.T)
        on_ground = ~on_deck
        if len(landings) == 2:
            on_ground &= shapely.intersects_xy(first_land, *xy.T)
        for landing, mask in zip(landings, (on_ground, ~(on_deck | on_ground))):
            land_z = landing.formation.surface.partition_heights(xy[mask])
            if not np.isfinite(land_z).all():
                return None
            points[mask, 2] += land_z
        points[on_deck, 2] += deck.height(xy[on_deck]) + BALLAST_DEPTH
        products.append((material, points, faces))
    return tuple(products)


def _paired_landings(first, second, recipe, extent):
    products = _landing_products((first, second), recipe, extent)
    if products is None:
        return None
    return replace(first, products=products), replace(second, products=())


def _fit_landing(
    source,
    deck,
    track,
    carried,
    ground,
    extent,
    blocked,
    *,
    maximum_axis_cut,
    continuation=None,
):
    fit = _land_profile(
        deck, carried, ground, source.covered_height, maximum_axis_cut=maximum_axis_cut
    )
    if fit is None:
        return None
    if continuation is not None:
        fit = _trim_landing_profile(fit, continuation)
        if fit is None:
            return None
    axis, ground_axis, tail, ribbon, bed = fit
    corridor = ribbon.difference(deck.footprint)
    roads = shapely.union_all(
        [
            route_area(line, width)
            for name, line, tags in source.viaduct_context
            if name == "transportation"
            and (width := at_grade_width(tags)) is not None
            and line.dwithin(corridor, width)
        ]
    )
    land = corridor.difference(blocked.union(roads))
    local = land.intersection(extent)
    if local.geom_type != "Polygon" or local.is_empty:
        return None
    deck_bed = (
        route_area(shapely.LineString(axis), BALLAST_WIDTH)
        .intersection(deck.footprint)
        .difference(
            shapely.union_all([deck.lane_space, *(area for _, area in deck.walks)])
        )
    )
    openings = local.boundary.intersection(
        shapely.union_all(
            [deck.footprint.boundary, extent.boundary, shapely.LineString(tail)]
        )
    )
    profile = SurfaceSampler(bed, xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M)
    formation = RailFormation(
        local,
        ground_axis,
        profile,
        open_ends=(
            *shapely.get_parts(openings),
            *((shapely.LineString(tail),) if continuation is not None else ()),
        ),
        gauge_m=track.recipe.gauge_m,
    )
    landing = ViaductRailLanding(
        deck,
        track.axis,
        deck_bed,
        land,
        formation,
        (),
        carried,
        ground,
        maximum_axis_cut,
        shapely.LineString(axis),
        corridor.envelope,
    )
    products = _landing_products((landing,), track.recipe, extent)
    return None if products is None else replace(landing, products=products)


def plan_viaduct_rail_landings(source, decks, extent, blocked):
    graph = getattr(source, "transport_graph", None)
    if graph is None:
        return ()
    ports = {
        (p.structure.domain[1], tuple(source.metric(*geography(p.ground.point))[0]))
        for p in graph.portals
        if p.ground.domain[0] == "rail" and p.structure.domain[2] == "bridge"
    }
    if not ports:
        return ()
    candidates = []
    for deck in decks:
        for track in deck.tracks:
            for reach, carried, ground in _end_candidates(
                source, deck, track, extent, ports
            ):
                candidates.append((reach, deck, track, carried, ground))
    candidates.sort(key=lambda candidate: candidate[0] > BALLAST_WIDTH / 2)
    landings = []
    fitted_tracks = {}
    fitted_ends = set()
    for maximum_axis_cut in (MAXIMUM_BALLAST_CUT, MAXIMUM_LANDING_AXIS_CUT_M):
        rejected = []
        for candidate in candidates:
            _, deck, track, carried, ground = candidate
            key = id(deck), track.axis
            end = key, carried.coords[-1]
            if end in fitted_ends:
                continue
            fit = _fit_landing(
                source,
                deck,
                track,
                carried,
                ground,
                extent,
                blocked,
                maximum_axis_cut=maximum_axis_cut,
            )
            if fit is None:
                rejected.append(candidate)
                continue
            if key in fitted_tracks:
                previous = fitted_tracks[key]
                pair = _paired_landings(landings[previous], fit, track.recipe, extent)
                if pair is None:
                    rejected.append(candidate)
                    continue
                landings[previous], fit = pair
            else:
                fitted_tracks[key] = len(landings)
            landings.append(fit)
            fitted_ends.add(end)
            blocked = blocked.union(fit.formation.footprint)
        candidates = rejected
    return tuple(landings)


def _switch_seats(axis, neighbours, extent):
    stations = np.arange(PROFILE_SPACING_M, axis.length, PROFILE_SPACING_M)
    points = shapely.line_interpolate_point(axis, stations)
    others = shapely.union_all(neighbours)
    free = shapely.distance(points, others) >= BALLAST_WIDTH
    free &= shapely.covers(extent.buffer(-BALLAST_WIDTH), points)
    for station in stations[free][:3]:
        yield shapely.reverse(substring(axis, 0, station))


def connect_viaduct_turnouts(
    source, landings, courses, graph, extent, blocked, height, tunnels, overpasses
):
    if not landings or graph is None:
        return landings, []
    terminals = defaultdict(list)
    for i, (nodes, axis) in enumerate(courses):
        if nodes[0].cut is None:
            terminals[axis.coords[0]].append((i, axis))
        if nodes[-1].cut is None:
            terminals[axis.coords[-1]].append((i, axis.reverse()))
    resolved = list(landings)
    track_landings = defaultdict(list)
    for i, landing in enumerate(landings):
        track_landings[id(landing.deck), landing.track].append(i)
    junctions = []
    for i, landing in enumerate(landings):
        ports = terminals.get(landing.ground.coords[-1], ())
        if len(ports) != 3:
            continue
        matching = [
            (index, axis)
            for index, axis in ports
            if landing.ground.buffer(RAIL_CONTACT_TOLERANCE_M).covers(axis)
        ]
        if len(matching) != 1:
            continue
        ((index, axis),) = matching
        track = next(
            track for track in landing.deck.tracks if track.axis == landing.track
        )
        occupied = shapely.union_all(
            [
                blocked,
                *(
                    other.formation.footprint
                    for k, other in enumerate(resolved)
                    if k != i
                ),
                *(formation.footprint for formation, _ in junctions),
            ]
        )
        for continuation in _switch_seats(
            axis, [line for j, line in ports if j != index], extent
        ):
            shortened = _fit_landing(
                source,
                landing.deck,
                track,
                landing.carried,
                landing.ground,
                extent,
                occupied,
                maximum_axis_cut=landing.maximum_axis_cut_m,
                continuation=continuation,
            )
            if shortened is None:
                continue
            section = shortened.formation.open_ends[-1]
            if (
                section.geom_type != "LineString"
                or abs(section.length - BALLAST_WIDTH) > RAIL_CONTACT_TOLERANCE_M
            ):
                continue
            anchor = RailBallastAnchor(
                continuation, section, shortened.formation.surface
            )
            nearby = list(courses)
            nodes, course = courses[index]
            if course.coords[0] == axis.coords[0]:
                nearby[index] = (
                    (*nodes[:-1], replace(nodes[-1], cut=())),
                    continuation.reverse(),
                )
            else:
                nearby[index] = ((replace(nodes[0], cut=()), *nodes[1:]), continuation)
            junction = fit_anchored_ground_turnouts(
                nearby,
                graph,
                extent,
                occupied.union(shortened.formation.footprint),
                height,
                tunnels,
                overpasses,
                anchor,
                source.rail_design_for,
            )
            if junction is None:
                continue
            related = track_landings[id(landing.deck), landing.track]
            if len(related) == 2:
                a, b = related
                pair = _paired_landings(
                    shortened if a == i else resolved[a],
                    shortened if b == i else resolved[b],
                    track.recipe,
                    extent,
                )
                if pair is None:
                    continue
                resolved[a], resolved[b] = pair
            else:
                resolved[i] = shortened
            junctions.append(junction)
            break
    return tuple(resolved), junctions
