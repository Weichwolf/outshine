"""Infer elevated station openings from continuous rail and mapped platforms."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.elevated_rail import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    STATION_CLEARANCE,
    TRACK_HALF_WIDTH,
    deck_rail_mode,
    track_centreline,
)
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_approaches import rail_neighbors
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    build_rail_hardware,
)
from outshine.architecture.transport.rail_parameters import (
    PLATFORM_REACH_M,
)
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE
from outshine.geometry.polygons import polygons

PORTAL_HALF_WIDTH = 1.95
MINIMUM_LINTEL = 0.35
MAXIMUM_COVER_RISE_M = 3.0
MINIMUM_TRACK_ALIGNMENT = 0.9
MINIMUM_COVERED_FRACTION = 0.75
CONTACT_TOLERANCE = 2e-6
BOARDING_HEIGHT_M = 0.8
BOARDING_EDGE_TOLERANCE_M = 0.8


@dataclass(frozen=True)
class StationHall:
    openings: shapely.Geometry
    ballast: shapely.Geometry
    floor: float
    ceiling: float
    platform: shapely.Geometry | None = None
    roof: shapely.Geometry | None = None
    ceiling_limit: float = -np.inf
    approach_space: shapely.Geometry | None = None
    concourse: shapely.Geometry | None = None
    stairwells: shapely.Geometry | None = None
    upper_ceiling: float | None = None
    fitted_platforms: tuple = ()

    @property
    def platform_top(self):
        return self.floor + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + BOARDING_HEIGHT_M

    @property
    def footprint(self):
        return self.openings if self.roof is None else self.roof

    @property
    def at_grade(self):
        return self.roof is not None

    @property
    def lower_routes(self):
        return self.ballast

    @property
    def rail_space(self):
        return self.ballast if self.approach_space is None else self.approach_space

    def solid_below(self, outline):
        return outline.difference(self.openings, grid_size=1e-6)

    supports = ()

    def soffit(self, xy):
        return np.full(len(xy), self.ceiling)


def rail_inside_station(raw, track, end, outline, neighbors):
    mouth = shapely.Point(track.coords[end])
    outward = np.subtract(track.coords[end], track.coords[1 if end == 0 else -2])
    at = raw.project(mouth)
    candidates = [substring(raw, at, stop) for stop in (0, raw.length)]
    for tail in candidates:
        if tail.geom_type != "LineString" or tail.length < CONTACT_TOLERANCE:
            continue
        direction = np.subtract(tail.coords[1], tail.coords[0])
        if outward @ direction <= 0:
            continue
        ends = list(tail.coords)
        following = neighbors.get(ends[-1], ())
        if len(following) == 1:
            ends.extend(following[0].coords[1:])
        ends[0] = mouth.coords[0]
        route = shapely.LineString(ends)
        for part in shapely.get_parts(route.intersection(outline)):
            if part.geom_type != "LineString" or part.length <= PORTAL_HALF_WIDTH:
                continue
            if mouth.distance(shapely.Point(part.coords[-1])) < CONTACT_TOLERANCE:
                part = shapely.reverse(part)
            if mouth.distance(shapely.Point(part.coords[0])) < CONTACT_TOLERANCE:
                return shapely.LineString([mouth.coords[0], *part.coords[1:]])
    return None


def track_opening(route, half_width):
    xy = np.asarray(route.coords)
    direction = xy[1] - xy[0]
    outside = xy[0] - direction / np.linalg.norm(direction) * half_width
    extended = shapely.LineString(np.vstack((outside, xy)))
    return extended.buffer(half_width, cap_style="flat", join_style="mitre")


def with_station_platform(hall, outline, platforms, solid, forms):
    adjacent = platforms.query(hall.openings, "dwithin", BOARDING_EDGE_TOLERANCE_M)
    candidates = platforms.geometries[adjacent]
    areas = [shape for shape in candidates if shape.geom_type.endswith("Polygon")]
    if not areas:
        return hall
    platform = shapely.union_all(areas).intersection(
        outline.intersection(hall.openings.buffer(PLATFORM_REACH_M, quad_segs=2))
    )
    transfer = hall.openings.buffer(BOARDING_EDGE_TOLERANCE_M, quad_segs=2)
    boarding_edge = platform.buffer(BOARDING_EDGE_TOLERANCE_M, quad_segs=2)
    platform = platform.union(transfer.intersection(boarding_edge)).intersection(
        outline
    )
    conflicts = [
        other.polygon
        for index in solid.query(platform, "intersects")
        if (other := forms[index]).polygon != outline
        and other.bottom < hall.ceiling
        and other.top > hall.floor
    ]
    boarded = platform.difference(shapely.union_all([hall.openings, *conflicts]))
    if boarded.is_empty:
        return hall
    return replace(hall, openings=hall.openings.union(boarded), platform=boarded)


def surface_platform_index(features, *, paths=False):
    return shapely.STRtree(
        [
            footprint
            for name, geom, tags in features
            if name == "transportation"
            and tags.get("subclass") == "platform"
            and not tags.get("brunnel")
            and not tags.get("level")
            and not tags.get("layer")
            for footprint in (
                shapely.get_parts(geom) if paths else platform_outlines(geom)
            )
            if not paths
            or (footprint.geom_type == "LineString" and not footprint.is_ring)
        ]
    )


def _station_shed(outline, platforms, tracks, transitions, *, paths=False):
    inside = platforms.query(outline, "intersects")
    if not len(inside):
        return None
    boarding = shapely.union_all(
        shapely.make_valid(platforms.geometries[inside])
    ).intersection(outline)
    reach = boarding.buffer(PLATFORM_REACH_M)
    evidence = []
    spans = []
    for rail in tracks.geometries[tracks.query(outline, "crosses")]:
        span = rail.intersection(outline)
        if (
            span.geom_type != "LineString"
            or span.length * MINIMUM_COVERED_FRACTION <= 2 * PLATFORM_REACH_M
        ):
            continue
        ends = np.asarray(span.coords)[[0, -1]]
        # A surface line ending at a bridge or portal is not a terminal track.
        if any(
            tuple(end) in transitions and outline.contains(shapely.Point(end))
            for end in ends
        ):
            continue
        delta = ends[1] - ends[0]
        direction = delta / span.length
        beside = (
            span.intersection(reach).length >= MINIMUM_COVERED_FRACTION * span.length
        )
        if (
            beside
            or shapely.dwithin(
                shapely.points(ends), outline.boundary, CONTACT_TOLERANCE
            ).all()
        ):
            spans.append((rail, direction))
        if beside:
            evidence.append((span, direction))
    if len(evidence) < 2:
        return None
    first, along = max(evidence, key=lambda pair: pair[0].length)
    if not any(
        abs(direction @ along) >= MINIMUM_TRACK_ALIGNMENT
        and first.distance(span) >= BALLAST_WIDTH
        for span, direction in evidence
    ):
        return None
    return (reach.intersection(outline) if paths else boarding), [
        rail
        for rail, direction in spans
        if abs(direction @ along) >= MINIMUM_TRACK_ALIGNMENT
    ]


def _connect_station_parts(forms, extent, halls, spans, maximum_ground):
    if not spans:
        return
    tracks = shapely.STRtree(list(spans))
    clearance = BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + LOWER_CLEARANCE["rail"]
    links = {}
    for form in forms:
        outline = form.polygon
        raised = form.minimum_height >= clearance
        if (
            outline in halls
            or form.passages
            or (form.minimum_height and not raised)
            or not extent.intersects(outline)
        ):
            continue
        joins = []
        for rail in tracks.geometries[tracks.query(outline, "crosses")]:
            span = rail.intersection(outline)
            if span.geom_type != "LineString" or span.length < 2 * TRACK_HALF_WIDTH:
                continue
            ends = shapely.points(np.asarray(span.coords)[[0, -1]])
            if not shapely.dwithin(ends, outline.boundary, CONTACT_TOLERANCE).all():
                continue
            if raised:
                left, right = (
                    [
                        owner
                        for owner, bed in spans[rail]
                        if bed.dwithin(point, TRACK_HALF_WIDTH)
                    ]
                    for point in ends
                )
                if left and right and len(set(left + right)) > 1:
                    links.setdefault(left[0], []).append(span.buffer(TRACK_HALF_WIDTH))
            elif any(
                bed.intersection(outline).length >= TRACK_HALF_WIDTH
                for _, bed in spans[rail]
            ):
                joins.append(span)
        if len(joins) < 2:
            continue
        opening = shapely.union_all([line.buffer(TRACK_HALF_WIDTH) for line in joins])
        roof = opening.intersection(outline)
        ceiling = maximum_ground(roof) + clearance + 0.15
        if ceiling + MINIMUM_LINTEL <= form.top:
            halls[outline] = StationHall(
                opening,
                roof,
                form.bottom,
                ceiling,
                roof=roof,
                ceiling_limit=form.top - MINIMUM_LINTEL,
            )
    for outline, joins in links.items():
        hall = halls[outline]
        halls[outline] = replace(
            hall, approach_space=shapely.union_all([hall.rail_space, *joins])
        )


def plan_surface_station_halls(
    features, forms, extent, maximum_ground, routes=None, *, covers=None
):
    covers = covers or {}
    platforms = surface_platform_index(features)
    paths = surface_platform_index(features, paths=True)
    if not len(platforms.geometries) and not len(paths.geometries):
        return {}
    if routes is None:
        _, raw = rail_neighbors(features)
        routes = shapely.get_parts(
            shapely.line_merge(shapely.MultiLineString(list(raw.geometries)))
        )
    tracks = shapely.STRtree(routes)
    transitions = {
        end
        for name, geometry, tags in features
        if name == "transportation"
        and deck_rail_mode(tags)
        and (tags.get("brunnel") or tags.get("layer"))
        for line in shapely.get_parts(geometry)
        if line.geom_type == "LineString" and not line.is_empty
        for end in (line.coords[0], line.coords[-1])
    }
    result = {}
    spans = {}
    for form in forms:
        outline = form.polygon
        if form.minimum_height or form.passages or not extent.intersects(outline):
            continue
        inside = platforms.query(outline, "intersects")
        shed = _station_shed(outline, platforms, tracks, transitions) or _station_shed(
            outline, paths, tracks, transitions, paths=True
        )
        if shed is not None:
            boarding, rails = shed
        elif len(inside) and extent.covers(outline):
            boarding = shapely.union_all(
                shapely.make_valid(platforms.geometries[inside])
            ).intersection(outline)
            rails = tracks.geometries[tracks.query(outline, "crosses")]
        else:
            continue
        if boarding.area <= 1e-6:
            continue
        portals = outline.buffer(TRACK_HALF_WIDTH)
        openings = []
        approaches = []
        through = []
        covered = covers.get(outline, ())
        for rail in rails:
            for span in shapely.get_parts(rail.intersection(outline)):
                if (
                    span.geom_type == "LineString"
                    and span.length >= 2 * TRACK_HALF_WIDTH
                    and (
                        shed is not None
                        or (
                            span.distance(boarding) <= PLATFORM_REACH_M
                            and shapely.dwithin(
                                shapely.get_parts(span.boundary),
                                outline.boundary,
                                CONTACT_TOLERANCE,
                            ).all()
                        )
                    )
                ):
                    through.append((rail, span))
                    openings.append(
                        rail.buffer(
                            TRACK_HALF_WIDTH, cap_style="flat", join_style="mitre"
                        ).intersection(portals)
                    )
                    if any(
                        rail.intersection(axis).length >= 0.95 * axis.length
                        for axis in covered
                    ):
                        approaches.append(
                            rail.intersection(extent).buffer(TRACK_HALF_WIDTH)
                        )
                    break
        if not openings:
            continue
        mouths = shapely.union_all(openings, grid_size=1e-6)
        swept = mouths.intersection(outline)
        if shed is None:
            boarding = boarding.intersection(
                swept.buffer(PLATFORM_REACH_M, quad_segs=2)
            )
        else:
            # Reach selects a platform. Clipping its width can wall off the island.
            boarding = shapely.union_all(
                [
                    part
                    for part in polygons(boarding)
                    if part.dwithin(swept, PLATFORM_REACH_M)
                ]
            )
        clear = mouths.union(boarding, grid_size=1e-6)
        roof = clear.intersection(outline)
        ceiling = (
            maximum_ground(roof)
            + BALLAST_DEPTH
            + RAIL_TOP_ABOVE_BED
            + LOWER_CLEARANCE["rail"]
            + 0.15
        )
        supported_top = form.top + (MAXIMUM_COVER_RISE_M if outline in covers else 0.0)
        if shed is not None or supported_top - ceiling >= MINIMUM_LINTEL:
            result[outline] = StationHall(
                clear,
                swept,
                form.bottom,
                ceiling,
                roof=roof,
                ceiling_limit=max(form.top - MINIMUM_LINTEL, ceiling),
                approach_space=shapely.union_all([swept, *approaches])
                if approaches
                else None,
            )
            for rail, span in through:
                spans.setdefault(rail, []).append((outline, span))
    _connect_station_parts(forms, extent, result, spans, maximum_ground)
    return result


def plan_station_halls(features, decks, forms, approaches):
    if not decks or not forms:
        return {}, {}
    platforms = shapely.STRtree(
        [
            geom
            for name, geom, tags in features
            if name == "transportation" and tags.get("subclass") == "platform"
        ]
    )
    if len(platforms.geometries) == 0:
        return {}, {}
    neighbors = {
        mode: rail_neighbors(features, mode=mode)[0]
        for mode in {deck.mode for deck in decks}
    }
    solid = shapely.STRtree([form.polygon for form in forms])
    halls, routes = {}, {}
    for deck in decks:
        floor = deck.elevation
        ballast = floor + BALLAST_DEPTH
        ceiling = ballast + STATION_CLEARANCE
        for track in deck.tracks:
            originals = [
                line
                for line in deck.courses
                if line.buffer(CONTACT_TOLERANCE).covers(track)
            ]
            if len(originals) != 1:
                continue
            for end in (0, -1):
                if (track, end) in approaches:
                    continue
                mouth = shapely.Point(track.coords[end])
                targets = solid.query(mouth, "dwithin", CONTACT_TOLERANCE)
                if len(targets) != 1:
                    continue
                form = forms[targets[0]]
                outline = form.polygon
                if (
                    form.passages
                    or not form.bottom < floor
                    or form.top - ceiling < MINIMUM_LINTEL
                    or outline.boundary.distance(mouth) > CONTACT_TOLERANCE
                    or not len(platforms.query(outline, "intersects"))
                ):
                    continue
                existing = halls.get(outline)
                if (
                    existing is not None
                    and abs(existing.floor - floor) > CONTACT_TOLERANCE
                ):
                    continue
                route = rail_inside_station(
                    originals[0], track, end, outline, neighbors[deck.mode]
                )
                if route is None:
                    continue
                conflicts = shapely.union_all(
                    [
                        other.polygon
                        for i in solid.query(
                            route.buffer(PORTAL_HALF_WIDTH), "intersects"
                        )
                        if (other := forms[i]) is not form
                        and other.bottom < ceiling
                        and other.top > floor
                    ]
                )
                occupied = conflicts.buffer(PORTAL_HALF_WIDTH + CONTACT_TOLERANCE)
                if existing is not None:
                    occupied = occupied.union(
                        existing.ballast.buffer(BALLAST_WIDTH / 2 + CONTACT_TOLERANCE)
                    )
                blocked = route.intersection(occupied)
                if not blocked.is_empty:
                    first = np.min(
                        shapely.line_locate_point(
                            route, shapely.points(shapely.get_coordinates(blocked))
                        )
                    )
                    route = (
                        substring(route, 0, first - 0.05)
                        if first > PORTAL_HALF_WIDTH + 0.05
                        else None
                    )
                if route is None or route.is_empty:
                    continue
                opening = track_opening(route, PORTAL_HALF_WIDTH)
                if opening.is_empty or opening.intersection(outline).intersects(
                    conflicts
                ):
                    continue
                bearing = track_opening(route, BALLAST_WIDTH / 2).intersection(outline)
                if (
                    existing is not None
                    and bearing.intersection(existing.ballast).area > 1e-6
                ):
                    continue
                centreline = np.asarray(route.coords)
                # Include the existing dry approach when checking the continuous rail sweep.
                start = centreline if end == 0 else routes.get((track, 0))
                stop = centreline if end == -1 else None
                joined = track_centreline(
                    track,
                    approaches.get((track, 0)),
                    approaches.get((track, -1)),
                    (start, stop),
                )
                hardware, _ = build_rail_hardware(joined, ballast)
                if hardware is None:
                    continue
                all_openings = (
                    opening if existing is None else existing.openings.union(opening)
                )
                beds = bearing if existing is None else existing.ballast.union(bearing)
                halls[outline] = StationHall(all_openings, beds, floor, ceiling)
                routes[(track, end)] = centreline
    return (
        {
            outline: with_station_platform(hall, outline, platforms, solid, forms)
            for outline, hall in halls.items()
        },
        routes,
    )
