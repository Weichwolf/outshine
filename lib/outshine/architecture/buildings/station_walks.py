"""Connect mapped station decks to raised platforms without altering the tracks."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.pedestrian_overpasses import (
    CORRIDOR_MARGIN_M,
    DECK_DEPTH_M,
    WIDTH_M,
    PedestrianOverpass,
    mapped_walking_decks,
    walking_deck_footprint,
    walking_deck_supports,
)
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.stair_branches import StairApron
from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    fit_stairway_with_rest,
)
from outshine.geometry.polygons import polygons

from .surface_platforms import MAXIMUM_CROSSFALL, LandingFan, PlatformLanding

JOIN_RUN_M = 1.5
APPROACH_RADIUS_M = 0.6
MAXIMUM_TOE_CORRECTION_M = 0.04
MAXIMUM_FLIGHT_RISERS = 17
PARTITION_GAP_M = 1.6
EXTERIOR_WALL_MARGIN_M = 0.45
RAIL_EDGE_MARGIN_M = 0.5
PLAN_TOLERANCE_M2 = 1e-6


def _platform_ramp(line, platforms, space):
    if line.is_empty or line.geom_type != "LineString":
        return line
    start, end = shapely.contains(
        space, shapely.points(np.asarray(line.coords)[[0, -1]])
    )
    if start == end:
        return line
    approach = line.reverse() if start else line
    stops = [
        approach.project(point)
        for path in platforms.geometries[platforms.query(approach, "crosses")]
        for point in shapely.get_parts(path.intersection(approach))
        if point.geom_type == "Point" and not space.intersects(point)
    ]
    if not stops:
        return line
    route = substring(approach, 0, max(stops))
    if route.intersects(space):
        return line
    return route.reverse() if start else route


def fit_platform_access(paved, halls):
    approaches = [h.approach_space for h in halls if h.approach_space is not None]
    if not approaches:
        return paved
    platforms = shapely.STRtree(
        [
            line
            for geometry, tags in paved
            if tags.get("subclass") == "platform"
            and not (tags.get("layer") or tags.get("brunnel") or tags.get("level"))
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString" and not line.is_ring
        ]
    )
    if not len(platforms.geometries):
        return paved
    space = shapely.union_all(approaches)
    shapely.prepare(space)
    return [
        (_platform_ramp(line, platforms, space), tags)
        if tags.get("subclass") == "footway"
        and tags.get("ramp") in (1, "1", "yes")
        and not (tags.get("layer") or tags.get("brunnel") or tags.get("level"))
        else (line, tags)
        for line, tags in paved
    ]


def _approach(toe, direction, platform, connected, stair):
    stand = shapely.Point(toe - (APPROACH_RADIUS_M + 0.1) * direction)
    safe = connected.buffer(-APPROACH_RADIUS_M)
    boarding = platform.difference(stair.footprint).buffer(-APPROACH_RADIUS_M)
    for region in polygons(safe):
        if not region.covers(stand):
            continue
        target = region.intersection(boarding)
        if target.is_empty:
            return None
        near = shapely.get_point(shapely.shortest_line(stand, target), -1)
        path = shapely.remove_repeated_points(
            shapely.LineString([shapely.Point(toe), stand, near])
        )
        swept = path.buffer(APPROACH_RADIUS_M, cap_style="flat")
        if swept.difference(connected, grid_size=1e-6).area <= PLAN_TOLERANCE_M2:
            return path
    return None


def _landing_fan(platform, area, edge, top, direction):
    """Carry the stair head grade across the walking strip before blending sideways."""
    start = edge.mean(axis=0)
    run = 2 * JOIN_RUN_M
    end = start - run * direction
    # A platform within its own crossfall limit may still be too steep
    # across an oblique stair. Retain compliant transverse profiles.
    side = direction[::-1] * [-1, 1]
    centres = np.linspace(start - JOIN_RUN_M * direction, end, 4)
    profiles = centres[:, None] + np.outer(
        [-APPROACH_RADIUS_M, APPROACH_RADIUS_M], side
    )
    levels = platform.heights(profiles.reshape(-1, 2)).reshape(-1, 2)
    if (
        np.max(abs(np.diff(levels, axis=1)))
        <= 2 * APPROACH_RADIUS_M * MAXIMUM_CROSSFALL + 1e-9
    ):
        return None
    axis = shapely.LineString([start, end])
    strip = axis.buffer(APPROACH_RADIUS_M, cap_style="flat")
    shoulder = APPROACH_RADIUS_M
    if (
        not area.buffer(2e-6).covers(strip)
        or any(strip.dwithin(line, shoulder) for line in platform.boarding_edges)
        or any(
            strip.dwithin(shapely.LineString(other.edge), shoulder + other.run)
            or (
                other.fan
                and strip.dwithin(other.fan.footprint, shoulder + other.fan.shoulder)
            )
            for other in platform.landings
        )
    ):
        return None
    grade = (top - platform.heights(end[None])[0]) / run
    # Start level across the stair edge. Open two folds towards the deck
    # so the centre recovers its crossfall without a steep side shoulder.
    cross = (levels[-1, 1] - levels[-1, 0]) / (2 * APPROACH_RADIUS_M)
    cross = np.clip(cross, -MAXIMUM_CROSSFALL + 0.0002, MAXIMUM_CROSSFALL - 0.0002)
    spread = abs(cross) * APPROACH_RADIUS_M / JOIN_RUN_M
    if abs(grade) + spread > MAXIMUM_GRADE:
        return None
    folds = shapely.LineString([profiles[0, 0], start, profiles[0, 1]])
    fan = LandingFan(
        strip, shoulder, folds, grade * direction, cross * side, -spread * direction
    )
    samples = shapely.get_coordinates(strip.boundary.segmentize(APPROACH_RADIUS_M))
    change = top + fan.rise(samples - start) - platform.heights(samples)
    return fan if np.max(abs(change)) <= MAXIMUM_TOE_CORRECTION_M else None


def _descent_landing(platform, area, edge, top, direction, approach):
    # Keep the existing descent when there is no room to fit a new
    # approach. A failed local grade trial cannot remove a stair.
    original = PlatformLanding(edge, top, JOIN_RUN_M, approach)
    join = shapely.LineString(edge)
    offset = min(
        (join.distance(line) for line in platform.boarding_edges), default=np.inf
    )
    run = min(JOIN_RUN_M, offset - 0.05)
    if run < APPROACH_RADIUS_M:
        return original
    fan = _landing_fan(platform, area, edge, top, direction)
    return replace(original, run=run, fan=fan) if fan else original


def _platform_descent(platform, stair, apron, head, foot):
    """Refit a straight ground flight without moving its lower contact."""
    point = np.asarray(head.point)
    top = float(platform.heights(point[None])[0])
    edge = shapely.LineString(head.edge)
    if (
        platform.end_ramp is not None
        or top <= max(head.elevation, foot.elevation) + 0.10
        or np.max(abs(platform.heights(head.edge) - top)) > MAXIMUM_TOE_CORRECTION_M
        or any(
            edge.dwithin(shapely.LineString(limit.edge), limit.run + JOIN_RUN_M)
            for limit in platform.landings
        )
    ):
        return None
    area = platform.footprint.union(apron.footprint, grid_size=1e-6)
    if area.geom_type != "Polygon" or not area.buffer(2e-6).covers(edge):
        return None
    direction = np.asarray(foot.point) - point
    direction /= np.linalg.norm(direction)
    approach = _approach(point, direction, platform.footprint, area, stair)
    if approach is None:
        return None
    path = shapely.LineString([foot.point, head.point])
    fitted = fit_stairway_with_rest(
        path,
        edge.length,
        foot.elevation,
        top,
        stair.material,
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if fitted is None or fitted.footprint.hausdorff_distance(stair.footprint) > 2e-6:
        return None
    landing = _descent_landing(platform, area, head.edge, top, direction, approach)
    return replace(
        platform, footprint=area, landings=(*platform.landings, landing)
    ), fitted


def fit_platform_descents(platforms, stairs, aprons, transport):
    """Join a stair apron to a boarding surface opposite a lower walking route."""
    if not platforms or not stairs or not aprons:
        return platforms, {}, set()
    lower = shapely.STRtree(
        [
            shapely.get_point(line, end)
            for geometry, tags in transport
            if tags.get("subclass") in ("footway", "pedestrian", "corridor")
            and (
                str(tags.get("level")) in ("-1", "-1.0")
                or tags.get("brunnel") == "tunnel"
            )
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString" and not line.is_empty
            for end in (0, -1)
        ]
    )
    result = list(platforms)
    replacements, consumed = {}, set()
    for stair in stairs:
        ends = [
            lower.query(shapely.Point(port.point), "dwithin", 2e-6).size > 0
            for port in stair.ports
        ]
        if sum(ends) != 1:
            continue
        foot, head = stair.ports if ends[0] else reversed(stair.ports)
        edge = shapely.LineString(head.edge)
        caps = [
            a
            for a in aprons
            if type(a) is StairApron and a.edge.equals(edge) and id(a) not in consumed
        ]
        if len(caps) != 1:
            continue
        cap = caps[0]
        sites = [
            i for i, p in enumerate(result) if p.footprint.dwithin(cap.footprint, 2e-6)
        ]
        if len(sites) != 1:
            continue
        i = sites[0]
        fit = _platform_descent(result[i], stair, cap, head, foot)
        if fit is not None:
            result[i], replacements[id(stair)] = fit
            consumed.add(id(cap))
    return tuple(result), replacements, consumed


def _open_platform_bay(platform, stair, allowed):
    common = platform.footprint.union(stair.footprint, grid_size=1e-6)
    half = PARTITION_GAP_M / 2
    gaps = common.buffer(half, quad_segs=4).buffer(-half, quad_segs=4)
    infill = gaps.intersection(allowed).difference(common, grid_size=1e-6)
    infill = infill.intersection(stair.footprint.buffer(PARTITION_GAP_M))
    edges = platform.footprint.boundary.buffer(2e-6)
    bays = [
        area
        for area in polygons(infill)
        if area.area >= 0.25 and area.boundary.intersection(edges).length > 0.5
    ]
    footprint = shapely.union_all([platform.footprint, *bays], grid_size=1e-6)
    if footprint.geom_type != "Polygon":
        return platform
    return replace(platform, footprint=footprint)


def fit_platform_flight(path, platforms, top, material, occupied, rails):
    xy = np.asarray(path.coords)
    toe = shapely.Point(xy[0])
    candidates = [
        (i, platform)
        for i, platform in enumerate(platforms)
        if platform.footprint.dwithin(toe, WIDTH_M / 2)
    ]
    if len(candidates) != 1:
        return None
    index, platform = candidates[0]
    bottom = float(platform.heights(xy[:1])[0])
    if bottom >= top - 0.10:
        return None
    stair = fit_stairway_with_rest(
        path,
        WIDTH_M,
        bottom,
        top,
        material,
        rest_depth=JOIN_RUN_M,
        max_risers=MAXIMUM_FLIGHT_RISERS,
    )
    if stair is None or stair.footprint.intersection(occupied).area > PLAN_TOLERANCE_M2:
        return None
    edge = stair.ports[0].edge
    join = shapely.LineString(edge)
    blend_run = (
        min(JOIN_RUN_M, rails.distance(join) - 0.05)
        if not rails.is_empty
        else JOIN_RUN_M
    )
    direction = xy[1] - xy[0]
    direction /= np.linalg.norm(direction)
    apron = shapely.set_precision(
        shapely.Polygon(np.r_[edge, edge[::-1] - direction * JOIN_RUN_M]), 1e-6
    )
    footprint = platform.footprint.union(apron, grid_size=1e-6).difference(
        stair.footprint, grid_size=1e-6
    )
    if (
        footprint.geom_type != "Polygon"
        or join.difference(footprint.buffer(2e-6)).length > 1e-5
        or apron.intersection(occupied).area > PLAN_TOLERANCE_M2
        or blend_run < APPROACH_RADIUS_M
        or any(
            shapely.LineString(limit.edge).dwithin(join, limit.run + blend_run)
            for limit in platform.landings
        )
        or np.max(np.abs(platform.heights(edge) - bottom)) > MAXIMUM_TOE_CORRECTION_M
    ):
        return None
    approach = _approach(xy[0], direction, platform.footprint, footprint, stair)
    if approach is None:
        return None
    return (
        stair,
        index,
        replace(
            platform,
            footprint=footprint,
            landings=(
                *platform.landings,
                PlatformLanding(edge, bottom, blend_run, approach),
            ),
        ),
    )


def _crossing_rails(deck, path, formations):
    crossed, highest = [], -np.inf
    for formation in formations:
        if not deck.intersects(formation.footprint):
            continue
        crossed.append(formation)
        mesh = formation.surface.mesh
        triangles = mesh.vertices[mesh.triangles]
        hit = shapely.intersects(shapely.polygons(triangles[:, :, :2]), deck)
        highest = max(highest, triangles[hit, :, 2].max(initial=-np.inf))
    if not any(
        axis.crosses(path)
        for formation in crossed
        for axis in formation.running_axes
        or (shapely.LineString(formation.centreline),)
    ):
        return (), -np.inf
    return crossed, highest + RAIL_TOP_ABOVE_BED


def _fit_station_walk(
    path, layer, material, flights, platforms, halls, rails, occupied
):
    footprint = walking_deck_footprint(path, flights)
    if footprint is None or footprint.is_empty:
        return None
    station = {
        outline: hall for outline, hall in halls.items() if outline.intersects(path)
    }
    domain = shapely.union_all(list(station))
    if not domain.covers(footprint) or not all(
        domain.covers(flight) for flight in flights
    ):
        return None
    crossed, head = _crossing_rails(footprint, path, rails)
    if not crossed or not np.isfinite(head):
        return None
    rail_space = shapely.union_all([rail.footprint for rail in rails])
    forbidden = shapely.union_all([rail_space, occupied], grid_size=1e-6)
    top = head + LOWER_CLEARANCE["rail"] + DECK_DEPTH_M + CORRIDOR_MARGIN_M
    ceiling = top + LOWER_CLEARANCE["path"]
    supports = walking_deck_supports(path, footprint, forbidden)
    if not supports or footprint.intersection(occupied).area > PLAN_TOLERANCE_M2:
        return None
    contacts = [
        fit_platform_flight(flight, platforms, top, material, forbidden, rail_space)
        for flight in flights
    ]
    if any(contact is None for contact in contacts):
        return None
    (first, a, left), (last, b, right) = contacts
    if (
        a == b
        or any(
            stair.footprint.intersection(footprint).area > PLAN_TOLERANCE_M2
            for stair in (first, last)
        )
        or first.footprint.intersection(last.footprint).area > PLAN_TOLERANCE_M2
    ):
        return None
    allowed = domain.buffer(-EXTERIOR_WALL_MARGIN_M).difference(
        occupied.union(rail_space.buffer(RAIL_EDGE_MARGIN_M))
    )
    left = _open_platform_bay(
        left, first, allowed.difference(right.footprint.union(last.footprint))
    )
    right = _open_platform_bay(
        right, last, allowed.difference(left.footprint.union(first.footprint))
    )
    landings = ((a, left), (b, right))
    rooms = shapely.union_all(
        [
            footprint,
            first.footprint,
            last.footprint,
            *(
                p.landings[-1].approach.buffer(APPROACH_RADIUS_M, cap_style="flat")
                for _, p in landings
            ),
            *(
                area
                for index, platform in landings
                for area in polygons(
                    platform.footprint.difference(
                        platforms[index].footprint, grid_size=1e-6
                    )
                )
            ),
        ],
        grid_size=1e-6,
    )
    if rooms.difference(domain).area > PLAN_TOLERANCE_M2:
        return None
    changed = {}
    for outline, hall in halls.items():
        inside = shapely.union_all(
            list(polygons(outline.intersection(rooms, grid_size=1e-6)))
        )
        if inside.area <= PLAN_TOLERANCE_M2:
            continue
        raised = max(hall.ceiling, ceiling)
        if raised > hall.ceiling_limit:
            return None
        changed[outline] = replace(
            hall,
            ceiling=raised,
            openings=hall.openings.union(inside, grid_size=1e-6),
            roof=hall.roof.union(inside, grid_size=1e-6),
        )
    deck = PedestrianOverpass(
        footprint,
        top,
        layer,
        material,
        path,
        tuple(shapely.normalize(flights)),
        (first, last),
        rail_space,
        supports,
    )
    return deck, changed, landings


def plan_station_walks(features, extent, platforms, halls, rails, structures, reserved):
    if len(platforms) < 2 or not halls or not rails:
        return (), platforms
    structures = shapely.union_all(
        [*reserved, *(outline for outline in structures if outline not in halls)],
        grid_size=1e-6,
    )
    decks, platforms = [], list(platforms)
    for path, layer, material, flights in mapped_walking_decks(features, extent):
        fitted = _fit_station_walk(
            path, layer, material, flights, platforms, halls, rails, structures
        )
        if fitted is None:
            continue
        deck, changed, landings = fitted
        decks.append(deck)
        halls.update(changed)
        for index, platform in landings:
            platforms[index] = platform
        structures = shapely.union_all(
            [structures, deck.footprint, *(stair.footprint for stair in deck.stairs)],
            grid_size=1e-6,
        )
    return tuple(decks), tuple(platforms)


def open_crossing_walk(halls, walk, platform, height):
    """Open the station shell and foundation along a fitted public approach."""
    changed = {}
    for outline, hall in halls.items():
        if not hall.at_grade or not outline.intersects(platform):
            continue
        inside = walk.intersection(outline, grid_size=1e-6)
        if inside.area <= PLAN_TOLERANCE_M2:
            continue
        if hall.concourse is not None and hall.concourse.intersects(inside):
            return False
        points = shapely.get_coordinates(inside.segmentize(JOIN_RUN_M))
        if not np.all(height(points) + LOWER_CLEARANCE["path"] <= hall.ceiling):
            return False
        changed[outline] = replace(
            hall,
            openings=hall.openings.union(inside, grid_size=1e-6),
            roof=hall.roof.union(inside, grid_size=1e-6),
        )
    halls.update(changed)
    return True
