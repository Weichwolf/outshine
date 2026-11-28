"""Fit mapped cycleway approaches to the carried surface of a water bridge."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring

from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width
from outshine.transport.bridge_approach import APPROACH_REACH
from outshine.transport.bridge_passages import (
    Passage,
    PassageRoute,
    floor_mesh,
    route_sections,
)
from outshine.transport.bridges import STAIR_SOFFIT_THICKNESS
from outshine.transport.deck_walk_links import (
    DeckWalkLink,
    fit_deck_link,
    stair_outline,
)
from outshine.transport.endpoint_grades import (
    fit_section_heights,
    plan_endpoint_transition,
)
from outshine.transport.passage_pavement import (
    MAXIMUM_GRADE,
    sample_profile,
    section_grade_bounds,
)
from outshine.transport.stairs import Stairway, fit_stairway
from outshine.transport.water_span import WaterSpan

STAIR_HEADROOM = 2.10
STAIR_SIDE_CLEARANCE = 0.22


@dataclass(frozen=True)
class CyclewayLanding:
    span: WaterSpan
    path: Passage
    stairs: tuple[tuple[int, Stairway, DeckWalkLink], ...]
    recess: shapely.Geometry | None = None


def mapped_cycleway_landings(features):
    banks, decks = defaultdict(dict), defaultdict(set)
    for name, geometry, tags in features:
        if name != "transportation" or tags.get("subclass") != "cycleway":
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            if tags.get("brunnel") == "bridge":
                decks[tags.get("layer", 1)].update((line.coords[0], line.coords[-1]))
            elif at_grade_width(tags) is not None:
                for oriented in (line, shapely.reverse(line)):
                    banks[oriented.coords[0]][oriented.wkb] = oriented
    return banks, decks


def deck_edge(start, forward, width, outline):
    side = forward[::-1] * [1, -1]
    offsets = start + np.outer([width / 2, -width / 2], side)
    probes = shapely.linestrings(
        offsets[:, None, :] + np.outer([-width / 4, width / 4], forward)
    )
    hits = shapely.intersection(probes, outline.boundary)
    if not np.all(shapely.get_type_id(hits) == 0):
        return None
    edge = shapely.get_coordinates(hits)
    if len(edge) != 2 or not outline.boundary.buffer(2e-6).covers(LineString(edge)):
        return None
    return edge


def fit_cycleway(line, edge, crossing, ground, domain, blocked, width, length):
    path = substring(line, 0, length)
    layout = route_sections(path, width, spread_miters=True)
    if layout is None:
        return None
    station, sections, _, _ = layout
    sections[0] = edge
    outline = Polygon(np.vstack((sections[:, 0], sections[::-1, 1])))
    if not outline.is_valid or not domain.covers(outline):
        return None
    if outline.intersection(blocked).area > 1e-5:
        return None
    route = PassageRoute(
        path, station, sections, outline, (), np.empty(0), "paving", ()
    )
    surface = sample_profile(route, ground, start_height=crossing.span.height)
    tail = shapely.get_coordinates(
        shapely.line_interpolate_point(line, [length - 0.5, length + 0.5])
    )
    ends = ground.heights(tail)
    if not np.isfinite(ends).all() or not np.isfinite(surface.prior).all():
        return None
    xy = np.asarray(path.coords)
    direction = xy[1] - xy[0]
    direction /= np.linalg.norm(direction)
    elevation = surface.prior[[0, -1]]
    grades = (
        crossing.span.grade * (direction @ crossing.span.direction),
        ends[1] - ends[0],
    )
    if max(map(abs, grades)) > MAXIMUM_GRADE:
        return None
    try:
        panels, gains, biases = surface.longitudinal_grade_terms(route)
    except np.linalg.LinAlgError:
        return None
    if not np.isfinite(gains).all() or not np.isfinite(biases).all():
        return None
    profile, _ = plan_endpoint_transition(*elevation, length, *grades)
    heights = None if profile is None else profile.evaluate(station)
    if (
        heights is None
        or np.max(abs(np.diff(heights)[panels] * gains + biases)) > MAXIMUM_GRADE + 1e-6
    ):
        bounds = section_grade_bounds(station, panels, gains, biases)
        heights = (
            None
            if bounds is None
            else fit_section_heights(station, elevation, grades, bounds)
        )
    if (
        heights is None
        or np.max(abs(np.diff(heights)[panels] * gains + biases)) > MAXIMUM_GRADE + 1e-6
    ):
        return None
    return replace(floor_mesh(route, heights, surface), joined_edge=LineString(edge))


def mapped_stair_flights(features):
    flights = defaultdict(dict)
    for name, geometry, tags in features:
        if name != "transportation" or tags.get("subclass") != "steps":
            continue
        if at_grade_width(tags) is None:
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type == "LineString" and not line.is_empty:
                line = shapely.normalize(line)
                flights[frozenset((line.coords[0], line.coords[-1]))][line.wkb] = line
    return flights


def covered_stairway(flight, width, height, stair, crossing, water):
    roof = crossing.footprint
    if stair.footprint.intersection(roof).area <= 1e-5:
        return fit_stairway(flight, width, height, stair.material), None

    shoulder = roof.buffer(width / 2 + STAIR_SIDE_CLEARANCE, quad_segs=2)
    cuts = shapely.get_coordinates(flight.intersection(shoulder.boundary))
    if len(cuts):
        xy = np.vstack((flight.coords, cuts))
        stations = shapely.line_locate_point(flight, shapely.points(xy))
        indices = np.argsort(stations, kind="stable")
        ordered = stations[indices]
        flight = LineString(xy[indices[np.r_[True, np.diff(ordered) > 1e-6]]])

    def ceilings(sections, depth):
        bounds = []
        for overlap in shapely.intersection(shapely.make_valid(sections), roof):
            xy = shapely.get_coordinates(overlap)
            bounds.append(
                crossing.span.height(xy).min() - depth - STAIR_HEADROOM - 1e-5
                if len(xy)
                else np.inf
            )
        return bounds

    depths = (crossing.thickness,)
    if STAIR_SOFFIT_THICKNESS < crossing.thickness:
        depths += (STAIR_SOFFIT_THICKNESS,)
    for depth in depths:
        fitted = fit_stairway(
            flight,
            width,
            height,
            stair.material,
            ceiling=lambda sections, thickness=depth: ceilings(sections, thickness),
        )
        if fitted is None:
            continue
        if depth == crossing.thickness:
            return fitted, None
        recess = fitted.footprint.buffer(
            STAIR_SIDE_CLEARANCE, join_style="mitre"
        ).intersection(roof)
        if roof.difference(recess).area > 1e-5 and not recess.intersects(water):
            return fitted, recess
    return None, None


def stair_transition(stair, line, path, crossing, ground, domain, occupied, water):
    point = np.asarray(line.coords[-1])
    width = np.linalg.norm(stair.ports[0].edge[1] - stair.ports[0].edge[0])
    elevations = path.surface.partition_heights
    target = float(elevations(point[None])[0])
    if not np.isfinite(target):
        return None

    def terrain(xy):
        heights = ground.heights(xy)
        heights[-1] = level
        return heights

    for setback in np.linspace(width, 2 * width, 19):
        if setback + width >= line.length:
            break
        level = target
        cut = line.length - setback
        flight = substring(line, 0, cut)
        trimmed = fit_stairway(flight, width, terrain, stair.material)
        if trimmed is None or trimmed.footprint.intersection(occupied).area > 1e-5:
            continue
        port = trimmed.ports[-1]
        stair_edge = LineString(port.edge)
        tail = substring(line, cut, line.length)
        outline = stair_outline(tail, width, port)
        if outline is None:
            continue
        area = outline.difference(
            trimmed.footprint.union(path.footprint), grid_size=1e-6
        )
        for part in shapely.get_parts(area):
            if part.geom_type != "Polygon" or not domain.covers(part):
                continue
            if not part.boundary.buffer(2e-6).covers(stair_edge):
                continue
            if part.intersection(occupied.union(crossing.footprint)).area > 1e-5:
                continue
            contact = part.boundary.intersection(
                path.footprint.boundary, grid_size=1e-6
            )
            if contact.length < width / 2:
                continue
            xy = shapely.get_coordinates(shapely.segmentize(contact, width / 20))
            z = elevations(xy)
            allowance = MAXIMUM_GRADE * shapely.distance(stair_edge, shapely.points(xy))
            low, high = (z - allowance).max(), (z + allowance).min()
            if not np.isfinite([low, high]).all() or low > high:
                continue
            level = (low + high) / 2
            trimmed, recess = covered_stairway(
                flight, width, terrain, trimmed, crossing, water
            )
            if trimmed is None or trimmed.footprint.intersection(occupied).area > 1e-5:
                continue
            port = trimmed.ports[-1]
            fitted = fit_deck_link(
                part,
                ground,
                ground.lattice_origin,
                port,
                elevations,
                stair_edge,
                contact,
                (),
            )
            if fitted is not None:
                mesh, ground_z = fitted
                link = DeckWalkLink(
                    part,
                    mesh,
                    ground_z,
                    stair.material,
                    stair_edge,
                    contact,
                    (),
                    tail,
                    id(crossing.span),
                )
                return trimmed, link, recess
    return None


def join_stair_flights(
    path, crossing, stairs, flights, ground, domain, occupied, water
):
    joined, recesses = [], []
    stair_footprints = [stair.footprint for stair in stairs]
    for i in np.flatnonzero(
        shapely.area(shapely.intersection(stair_footprints, path.footprint)) > 1e-5
    ):
        stair = stairs[i]
        ends = tuple(port.point for port in stair.ports)
        sources = flights.get(frozenset(ends), {})
        matches = [
            point
            for point in ends
            if shapely.dwithin(path.route.line, Point(point), 2e-6)
        ]
        if len(sources) != 1 or len(matches) != 1:
            return None
        line = next(iter(sources.values()))
        if line.coords[0] == matches[0]:
            line = shapely.reverse(line)
        blocked = shapely.union_all(
            [
                occupied,
                path.footprint,
                *stair_footprints[:i],
                *stair_footprints[i + 1 :],
            ]
        )
        result = stair_transition(
            stair, line, path, crossing, ground, domain, blocked, water
        )
        if result is None:
            return None
        trimmed, link, recess = result
        if recess is not None:
            recesses.append(recess)
        joined.append((i, trimmed, link))
        stair_footprints[i] = trimmed.footprint.union(link.footprint)
    return tuple(joined), shapely.union_all(recesses) if recesses else None


def cycleway_approaches(
    features, crossings, ground_factory, domain, occupied, stairs, *, water
):
    if not any(
        c.pedestrian_paving is not None and not c.pedestrian_paving.is_empty
        for c in crossings
    ):
        return
    width = ROAD_WIDTH["path"]
    banks, decks = mapped_cycleway_landings(features)
    ground = None
    stair_flights = mapped_stair_flights(features) if stairs else {}
    stairs = list(stairs)
    for crossing in crossings:
        carried = crossing.pedestrian_paving
        if carried is None or carried.is_empty:
            continue
        other_decks = shapely.union_all(
            [item.footprint for item in crossings if item is not crossing]
        )
        contacts = decks[crossing.layer] & banks.keys()
        for end in sorted(contacts):
            if not (
                len(banks[end]) == 1
                and shapely.dwithin(carried, Point(end), width / 4)
                and shapely.dwithin(crossing.footprint.boundary, Point(end), width / 4)
            ):
                continue
            line = next(iter(banks[end].values()))
            xyz = np.asarray(line.coords)
            direction = xyz[1] - xyz[0]
            if np.linalg.norm(direction) <= 1e-6:
                continue
            direction /= np.linalg.norm(direction)
            edge = deck_edge(xyz[0], direction, width, crossing.footprint)
            if edge is None:
                continue
            guide = LineString(np.vstack((edge.mean(axis=0), xyz[1:])))
            reach = min(guide.length - 0.51, APPROACH_REACH)
            if ground is None:
                ground = ground_factory()
            blocked = occupied.union(other_decks)
            deck_blocked = blocked.union(crossing.footprint)
            for length in np.arange(12.0, reach, 2.0):
                fit = fit_cycleway(
                    guide, edge, crossing, ground, domain, deck_blocked, width, length
                )
                if fit is None:
                    continue
                linked = join_stair_flights(
                    fit, crossing, stairs, stair_flights, ground, domain, blocked, water
                )
                if linked is None:
                    continue
                attached, recess = linked
                for i, trimmed, _ in attached:
                    stairs[i] = trimmed
                occupied = shapely.union_all(
                    [
                        occupied,
                        fit.footprint,
                        *(link.footprint for _, _, link in attached),
                    ]
                )
                yield CyclewayLanding(crossing.span, fit, attached, recess)
                break
