"""Carry a high side road past a lower sidewalk before landing on terrain."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import route_sections
from outshine.terrain.ground_surface import (
    MINIMUM_CARRIED_AXIS_OVERLAP_M,
    GroundRouteReplacement,
    at_grade_width,
    ground_route_source,
    route_area,
)

from .bridge_approach import APPROACH_REACH
from .bridge_ground_crossings import (
    GroundCrossings,
    GroundRoadContact,
    ordinary_crosswalk,
)
from .deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from .road_bridge_terrain import (
    BRIDGEHEAD_GRADE_M,
    CONTACT_TOLERANCE_M,
    _continue_side_road,
)
from .road_bridge_trams import lower_routes_without_carried_trams
from .road_bridges import _clearance_width
from .road_grade_contacts import APPROACH_SLOPE_SAMPLE_M
from .road_grades import GRADE_LIMITS

PAVEMENT_AREA_TOLERANCE = 1e-7


@dataclass(frozen=True, slots=True)
class SideRoadSpans:
    footprint: shapely.Geometry
    crossing: GroundCrossings
    lower_walks: tuple
    replacements: tuple[GroundRouteReplacement, ...]
    approaches: tuple[GroundRoadContact, ...]


def _span_footprint(course, width, seam):
    sectioned = route_sections(course, width)
    if sectioned is None:
        return None
    sections = sectioned[1]
    opening = shapely.get_coordinates(seam)
    if np.linalg.norm(sections[0] - opening[[0, -1]]) > np.linalg.norm(
        sections[0] - opening[[-1, 0]]
    ):
        opening = opening[::-1]
    wing = shapely.Polygon(np.vstack((opening, sections[1:, 1], sections[:0:-1, 0])))
    return (wing, shapely.LineString(sections[-1])) if wing.is_valid else None


def _landing_station(course, end, ground, last_crossing, deck_floor):
    shoulder = end.width / 2
    samples = np.arange(
        last_crossing + shoulder,
        min(course.length - end.width, APPROACH_REACH),
        max(shoulder, APPROACH_SLOPE_SAMPLE_M),
    )
    xy = shapely.get_coordinates(shapely.line_interpolate_point(course, samples))
    covered = shapely.covers(ground.extent, shapely.points(xy))
    samples, xy = samples[covered], xy[covered]
    if not len(samples):
        return None
    reachable = ground.height(xy) >= deck_floor - end.grade * (
        samples - last_crossing - shoulder
    )
    return float(samples[reachable][0]) if reachable.any() else None


def _propose_span(end, top, ground, footprint, nearby, forbidden):
    contact = end.seam
    match = shapely.dwithin(
        shapely.points(top.vertices[:, :2]), contact, CONTACT_TOLERANCE_M
    )
    if not match.any():
        return None
    extended = _continue_side_road(
        end, nearby(shapely.Point(end.outside.coords[-1]).buffer(CONTACT_TOLERANCE_M))
    )
    course = extended.outside
    reach = min(course.length - end.width, 2 * BRIDGEHEAD_GRADE_M)
    if reach < end.width:
        return None
    approach = substring(course, 0, reach)
    lane = route_area(approach, end.width)
    walks = tuple(
        route_area(part, width)
        for part, tags in nearby(lane.buffer(end.width))
        if ordinary_crosswalk(tags)
        and part.crosses(approach)
        and (width := at_grade_width(tags)) is not None
    )
    protected_walks = shapely.union_all(walks)
    under = lane.intersection(protected_walks)
    if under.area <= PAVEMENT_AREA_TOLERANCE:
        return None
    stations = shapely.line_locate_point(
        course, shapely.points(shapely.get_coordinates(under))
    )
    last_crossing = float(stations.max())
    deck_floor = ground.maximum(under) + LOWER_CLEARANCE["path"] + SLAB_DEPTH
    if np.max(top.vertices[match, 2]) + end.grade * last_crossing < deck_floor:
        return None
    stop = _landing_station(course, end, ground, last_crossing, deck_floor)
    if stop is None:
        return None
    span = substring(course, 0, stop)
    parts = _span_footprint(span, end.width, contact)
    if parts is None:
        return None
    wing, tie = parts
    if (
        not ground.extent.covers(wing)
        or wing.intersection(forbidden).area > PAVEMENT_AREA_TOLERANCE
        or wing.intersection(footprint).area > PAVEMENT_AREA_TOLERANCE
        or not wing.boundary.buffer(CONTACT_TOLERANCE_M).covers(contact)
    ):
        return None

    inside = end.inside
    if shapely.get_point(inside, 0).dwithin(contact, CONTACT_TOLERANCE_M):
        inside = shapely.reverse(inside)
    inner = shapely.LineString([*inside.coords, *span.coords[1:]])
    replacements, lower = [], []
    owned = span.buffer(CONTACT_TOLERANCE_M, cap_style="flat")
    for part, tags in nearby(wing.buffer(end.width)):
        kind = tags.get("class")
        if (
            kind in GRADE_LIMITS
            and at_grade_width(tags) is not None
            and part.intersection(owned).length >= MINIMUM_CARRIED_AXIS_OVERLAP_M
        ):
            replacements.append(
                GroundRouteReplacement(ground_route_source(part, tags), inner)
            )
        elif ordinary_crosswalk(tags):
            if (width := at_grade_width(tags)) is not None:
                path = route_area(part, width)
                below = wing.intersection(path)
                if below.area > PAVEMENT_AREA_TOLERANCE:
                    lower.append((below, LOWER_CLEARANCE["path"], path))
        elif (width := _clearance_width(tags)) is not None and route_area(
            part, width
        ).intersection(wing).area > PAVEMENT_AREA_TOLERANCE:
            return None
    if not replacements:
        return None
    port = GroundRoadContact(
        inner, substring(course, stop, course.length), tie, end.width, end.grade
    )
    return wing, port, tuple(lower), tuple(replacements)


def plan_side_road_spans(
    footprint, crossing, top, ground, routes, forbidden, tram_tracks=()
):
    def nearby(area):
        rows = routes.query(area) if hasattr(routes, "query") else routes or ()
        if tram_tracks:
            rows = lower_routes_without_carried_trams(
                rows, footprint, tram_tracks, keep_exterior=True
            )
        return (
            (part, tags)
            for axis, tags in rows
            for part in shapely.get_parts(axis)
            if part.geom_type == "LineString"
        )

    overlays, ports, lower, replacements = [], {}, [], []
    for end in crossing.road_ends:
        trial = _propose_span(end, top, ground, footprint, nearby, forbidden)
        if trial is None:
            continue
        wing, port, walks, carried = trial
        overlays.append(wing)
        ports[end.seam] = port
        lower.extend(walks)
        replacements.extend(carried)
        forbidden = forbidden.union(wing)
    if not ports:
        return None
    combined = shapely.union_all(
        (footprint, *overlays), grid_size=CONTACT_TOLERANCE_M / 8
    )
    if combined.geom_type != "Polygon" or any(
        not combined.boundary.buffer(CONTACT_TOLERANCE_M).covers(p.seam)
        for p in ports.values()
    ):
        return None
    moved = replace(
        crossing,
        seams=tuple(
            ports[edge].seam if edge in ports else edge for edge in crossing.seams
        ),
        road_ends=tuple(ports.get(port.seam, port) for port in crossing.road_ends),
    )
    return SideRoadSpans(
        combined, moved, tuple(lower), tuple(replacements), tuple(ports.values())
    )
