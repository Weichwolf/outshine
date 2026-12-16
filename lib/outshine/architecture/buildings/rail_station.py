"""Infer elevated station openings from continuous rail and mapped platforms."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE
from outshine.architecture.transport.elevated_rail import (
    STATION_CLEARANCE,
    deck_rail_mode,
    track_centreline,
)
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_approaches import rail_neighbors
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailRecipe,
    build_rail_hardware,
)
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    PLATFORM_REACH_M,
    TRACK_HALF_WIDTH,
)
from outshine.geometry.polygons import polygonal_area, polygons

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
    bridge_entries: tuple = ()
    surface_joints: frozenset = frozenset()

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


def _station_approach(rail, outline, transitions):
    """Follow a unique adjoining bridge through the wall of a station shed."""
    for end in (0, -1):
        points = rail.coords
        joint = points[end]
        if joint not in transitions or not outline.contains(shapely.Point(joint)):
            continue
        bridge = transitions[joint]
        if bridge is None:
            return None
        pieces = [
            part
            for part in shapely.get_parts(bridge.intersection(outline))
            if part.geom_type == "LineString"
            and joint in (part.coords[0], part.coords[-1])
        ]
        if len(pieces) != 1:
            return None
        extension = list(pieces[0].coords)
        if extension[0] != joint:
            extension.reverse()
        if not outline.boundary.dwithin(
            shapely.Point(extension[-1]), CONTACT_TOLERANCE
        ):
            return None
        outgoing = np.subtract(extension[1], joint)
        incoming = np.subtract(joint, points[1 if end == 0 else -2])
        if incoming @ outgoing < MINIMUM_TRACK_ALIGNMENT * np.linalg.norm(
            incoming
        ) * np.linalg.norm(outgoing):
            return None
        points = list(points)
        if end == 0:
            points[:0] = extension[:0:-1]
        else:
            points.extend(extension[1:])
        rail = shapely.LineString(points)
    return rail


def _station_shed(outline, platforms, tracks, transitions, *, paths=False):
    inside = platforms.query(outline, "intersects")
    if not len(inside):
        return None
    mapped = shapely.union_all(shapely.make_valid(platforms.geometries[inside]))
    boarding = mapped.intersection(outline)
    reach = boarding.buffer(PLATFORM_REACH_M)
    evidence = []
    spans = []
    for rail in tracks.geometries[tracks.query(outline, "crosses")]:
        source = rail
        approach = _station_approach(rail, outline, transitions)
        if approach is None:
            continue
        if approach is not rail:
            # An enclosed platform can continue at deck height. Claim the
            # surface only where the boarding edge follows it out of the hall.
            outside = rail.difference(outline)
            if (
                outside.intersection(mapped.buffer(PLATFORM_REACH_M)).length
                <= PLATFORM_REACH_M
            ):
                continue
            rail = approach
        span = rail.intersection(outline)
        if (
            span.geom_type != "LineString"
            or span.length * MINIMUM_COVERED_FRACTION <= 2 * PLATFORM_REACH_M
        ):
            continue
        ends = np.asarray(span.coords)[[0, -1]]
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
            spans.append((rail, direction, source))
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
        (rail, source)
        for rail, direction, source in spans
        if abs(direction @ along) >= MINIMUM_TRACK_ALIGNMENT
    ]


def _connect_station_parts(forms, extent, halls, spans, maximum_ground):
    if not spans:
        return
    tracks = shapely.STRtree(list(spans))
    clearance = BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + LOWER_CLEARANCE["rail"]
    links = {}
    original = halls.copy()
    for form in forms:
        outline = form.polygon
        raised = form.minimum_height >= clearance
        if (
            form.passages
            or (form.minimum_height and not raised)
            or not extent.intersects(outline)
        ):
            continue
        joins = []
        owners = set()
        inherited = False
        existing = original.get(outline)
        cleared = existing.ballast.buffer(CONTACT_TOLERANCE) if existing else None
        for rail in tracks.geometries[tracks.query(outline, "crosses")]:
            span = rail.intersection(outline)
            if span.geom_type != "LineString" or span.length <= CONTACT_TOLERANCE:
                continue
            ends = shapely.points(np.asarray(span.coords)[[0, -1]])
            if not shapely.dwithin(ends, outline.boundary, CONTACT_TOLERANCE).all():
                continue
            if raised:
                if span.length < 2 * TRACK_HALF_WIDTH:
                    continue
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
            else:
                if cleared is not None and cleared.covers(span):
                    continue
                shared = set()
                for owner, bed in spans[rail]:
                    if owner == outline:
                        continue
                    if shapely.dwithin(ends, bed, CONTACT_TOLERANCE).all():
                        inherited = True
                        shared.add(owner)
                    elif (
                        existing is None
                        and span.length >= 2 * TRACK_HALF_WIDTH
                        and bed.intersection(outline).length >= TRACK_HALF_WIDTH
                    ):
                        shared.add(owner)
                if shared:
                    owners.update(shared)
                    joins.append(span)
        if not inherited and len(joins) < 2:
            continue
        opening = shapely.union_all([line.buffer(TRACK_HALF_WIDTH) for line in joins])
        ballast = polygonal_area(opening.intersection(outline))
        # An overlapping station wing must also clear the island between tracks.
        shared_floor = shapely.union_all(
            [
                polygonal_area(original[owner].openings.intersection(outline))
                for owner in owners
            ]
        )
        roof = ballast.union(shared_floor)
        ceiling = maximum_ground(roof) + clearance + 0.15
        limit = form.top - MINIMUM_LINTEL
        if existing is not None:
            hall = existing
            halls[outline] = replace(
                hall,
                openings=hall.openings.union(opening),
                ballast=hall.ballast.union(ballast),
                roof=hall.roof.union(ballast),
                ceiling=max(hall.ceiling, ceiling),
                ceiling_limit=max(hall.ceiling_limit, ceiling),
                approach_space=hall.rail_space.union(ballast)
                if hall.approach_space is not None
                else None,
            )
        elif (
            inherited
            or ceiling <= limit
            or shared_floor.difference(ballast).area > 1e-6
        ):
            halls[outline] = StationHall(
                opening.union(shared_floor),
                ballast,
                form.bottom,
                ceiling,
                roof=roof,
                ceiling_limit=max(limit, ceiling),
            )
    for outline, joins in links.items():
        hall = halls[outline]
        halls[outline] = replace(
            hall, approach_space=shapely.union_all([hall.rail_space, *joins])
        )

    _clear_overlapping_halls(halls, original, maximum_ground, clearance)


def _clear_overlapping_halls(halls, original, maximum_ground, clearance):
    """Keep the full track width clear where only a shoulder enters a wing."""
    if len(halls) < 2:
        return
    owners = shapely.STRtree(list(original))
    for outline, hall in halls.items():
        adjacent = [
            original[owner].rail_space
            for owner in owners.geometries[owners.query(outline, "intersects")]
            if owner != outline
        ]
        if not adjacent:
            continue
        envelope = shapely.union_all(adjacent, grid_size=1e-6)
        extra = polygonal_area(envelope.intersection(outline, grid_size=1e-6))
        if extra.difference(hall.ballast, grid_size=1e-6).area <= 1e-6:
            continue
        ceiling = max(hall.ceiling, maximum_ground(extra) + clearance + 0.15)
        halls[outline] = replace(
            hall,
            openings=polygonal_area(hall.openings.union(extra, grid_size=1e-6)),
            ballast=polygonal_area(hall.ballast.union(extra, grid_size=1e-6)),
            roof=polygonal_area(hall.roof.union(extra, grid_size=1e-6)),
            ceiling=ceiling,
            ceiling_limit=max(hall.ceiling_limit, ceiling),
            approach_space=polygonal_area(hall.rail_space.union(extra, grid_size=1e-6))
            if hall.approach_space is not None
            else None,
        )


def _station_transitions(features, covers):
    transitions = {}
    covered_tracks = {line for lines in covers.values() for line in lines}
    covered_ends = {}
    for axis in covered_tracks:
        for end in (axis.coords[0], axis.coords[-1]):
            covered_ends.setdefault(end, []).append(axis)
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or not deck_rail_mode(tags)
            or not (tags.get("brunnel") or tags.get("layer"))
        ):
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            if covered_tracks and shapely.normalize(line) in covered_tracks:
                continue
            # A shorter trace back inside the same gauge does not lead underground.
            ends = (line.coords[0], line.coords[-1])
            if (
                tags.get("class") == "rail"
                and tags.get("brunnel") == "tunnel"
                and tags.get("layer") is None
                and not tags.get("service")
                and any(
                    line.length < axis.length
                    and axis.buffer(RailRecipe().gauge_m / 2, cap_style="flat").covers(
                        line
                    )
                    for end in ends
                    for axis in covered_ends.get(end, ())
                )
            ):
                continue
            for end in ends:
                transitions[end] = (
                    line
                    if tags.get("brunnel") == "bridge" and end not in transitions
                    else None
                )
    return transitions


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
    transitions = _station_transitions(features, covers)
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
            rails = (
                (axis, axis)
                for axis in tracks.geometries[tracks.query(outline, "crosses")]
            )
        else:
            continue
        if boarding.area <= 1e-6:
            continue
        portals = outline.buffer(TRACK_HALF_WIDTH)
        openings = []
        approaches = []
        through = []
        entries = []
        covered = covers.get(outline, ())
        for rail, source in rails:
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
                    if rail is not source:
                        for end in (0, -1):
                            joint = source.coords[end]
                            if joint != rail.coords[end]:
                                entries.append((joint, source))
                                tip = shapely.Point(rail.coords[end])
                                openings.append(tip.buffer(TRACK_HALF_WIDTH))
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
        swept = polygonal_area(mouths.intersection(outline))
        if shed is None:
            boarding = polygonal_area(
                boarding.intersection(swept.buffer(PLATFORM_REACH_M, quad_segs=2))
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
        clear = polygonal_area(mouths.union(boarding, grid_size=1e-6))
        roof = polygonal_area(clear.intersection(outline))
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
                bridge_entries=tuple(entries),
                surface_joints=frozenset(
                    axis.coords[end] for axis in covered for end in (0, -1)
                ),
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
                    form.station is not None
                    or form.passages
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
