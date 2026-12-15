"""Continue a raised pedestrian junction across a hillside street."""

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, path_material, route_area
from outshine.terrain.wall_ground import WallGround

from .bank_junction import fit_junction, terminal_descent
from .bank_link import link_street
from .bank_walk import MAX_RETAINED_M, _exit, _panel, _section, _strip, receiving_walk
from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS
from .route_class import NON_PUBLIC
from .stair_continuations import _eligible
from .stair_walk_profile import WalkPanel
from .stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    fit_counted_stairway,
    fit_stairway_with_rest,
)


@dataclass(frozen=True)
class StreetTransition(WalkPanel):
    direction: np.ndarray
    terrain: Callable

    def heights(self, ground):
        xy = ground[:, :2]
        start = super().heights(ground)
        run = np.clip((xy - self.start) @ self.direction, 0, self.reach)
        tail = self.terrain(xy + (self.reach - run)[:, None] * self.direction)
        return start + (tail - start) * (run / self.reach)


def _road_panels(
    span, point, across, width, level, gradient, pavement, height, limit, reaches=(0, 0)
):
    # The crossing follows the landing slope. Carry its full section out
    # to a transverse cut on either side, clear of the next junction.
    along = across[::-1] * [1, -1]
    lips = np.array(
        [_section(point + side * across * span / 2, across, width) for side in (-1, 1)]
    )
    panels = [
        _panel(
            _strip(*lips),
            [*lips, lips[:, 0], lips[:, 1]],
            level,
            "road",
            point,
            gradient,
        )
    ]
    bed = pavement.buffer(2e-6)
    border = pavement.boundary.buffer(2e-6)
    for direction, minimum in zip((along, -along), reaches, strict=True):
        first = point + direction * width / 2
        edge = _section(first, direction, span)
        z = level + (edge - point) @ gradient
        best = None
        score = (np.inf, np.inf)
        # Use the shorter uninterrupted kerb up to a skew junction.
        # The regular sampling interval can otherwise leave a steep stub.
        stops = []
        for start in edge:
            ray = shapely.LineString([start, start + 10 * span * direction])
            gap = ray.difference(border)
            if not gap.is_empty:
                stops.append(gap.distance(shapely.Point(start)) - 4e-6)
        stations = np.arange(span / 2, 10 * span, span / 4)
        if stops and min(stops) >= span / 2:
            stations = np.r_[stations[stations < min(stops)], min(stops)]
        for reach in stations:
            last = edge + reach * direction
            if not bed.covers(_strip(edge, last)):
                break
            sides = shapely.MultiLineString(
                [[a, b] for a, b in zip(edge, last, strict=True)]
            )
            if not border.covers(sides):
                break
            if reach < minimum:
                continue
            levels = height(last)
            if not np.isfinite(levels).all():
                break
            # Leave a steep approach in place only when the new section
            # does not increase its existing peak grade.
            grade = np.max(abs(levels - z)) / reach
            candidate = grade, reach, last, sides
            if grade <= limit:
                section = height(np.linspace(*last, 17))
                # A curved tie-in transfers the change in crossfall into
                # longitudinal grade on the last row of triangles. Keep
                # straight sections within the limit as fallbacks while
                # searching for one with five percent grade reserve.
                error = np.max(abs(section - np.linspace(*levels, 17)))
                rank = (max(error, 0.001), grade)
                if np.isfinite(error) and rank < score:
                    score, best = rank, candidate
                if error <= 0.001 and grade <= limit * 0.95:
                    break
            elif not np.isfinite(score[0]):
                best = candidate
        if best is None:
            return
        grade, reach, last, sides = best
        if grade > limit:
            samples = height(np.linspace(edge, last, 33).reshape(-1, 2)).reshape(-1, 2)
            if (
                not np.isfinite(samples).all()
                or grade > np.max(abs(np.diff(samples, axis=0))) * 32 / reach
            ):
                return
        panels.append(
            StreetTransition(
                _strip(edge, last),
                shapely.LineString(),
                level,
                reach,
                "road",
                first,
                gradient,
                sides,
                direction,
                height,
            )
        )
    return panels


def _climb(start, direction, available, width, level, material, height):
    # Stop on the first section beyond the steep run that can receive
    # the whole walking width within the grade budget.
    for reach in np.arange(6 * width, available - width, width):
        far = _section(start + reach * direction, direction, width)
        z = height(np.linspace(*far, 11))
        if not np.isfinite(z).all():
            return
        beyond = height(np.linspace(*far, 11) + width * direction)
        if (
            not np.isfinite(beyond).all()
            or np.max(abs(beyond - z)) > MAXIMUM_GRADE * width
        ):
            continue
        for run in np.arange(2 * width, reach - 2 * GROUND_LANDING_M, width / 2):
            length = reach - run - GROUND_LANDING_M
            target = z.max() - MAXIMUM_GRADE * length
            if target - level < 0.6 or target > z.min():
                continue
            end = start + run * direction
            axis = shapely.LineString([start, end])
            stair = fit_stairway_with_rest(
                axis,
                width,
                level,
                target,
                material,
                rest_depth=GROUND_LANDING_M,
                max_risers=GROUND_FLIGHT_LIMIT,
            )
            if stair is None:
                continue
            last = stair.ports[-1].edge
            back = last + GROUND_LANDING_M * direction
            rest = _panel(
                _strip(last, back),
                [last, back],
                target,
                material,
                end,
                np.zeros(2),
                last,
            )
            yield (
                stair,
                (rest, _exit(back, far, target, material, direction, height)),
                axis,
            )
            return


def _junction(start, bend, centre, along, width, cross_edge, level, material, height):
    unit = along / np.linalg.norm(along)
    entry = centre + unit * width * 0.75
    ascent = next(
        _climb(
            entry,
            unit,
            np.linalg.norm(along) - width * 0.75,
            width,
            level,
            material,
            height,
        ),
        None,
    )
    if ascent is None:
        return
    port = ascent[0].ports[0].edge
    line = shapely.LineString([start.mean(axis=0), bend, centre, entry])
    area = route_area(line, width).union(
        shapely.MultiPoint(
            [*cross_edge, *port, centre, *_section(centre, unit, width)]
        ).convex_hull
    )
    cuts = [start, port, cross_edge]
    if not area.boundary.buffer(3e-6).covers(shapely.MultiLineString(cuts)):
        return
    return ascent, _panel(area, cuts, level, material, centre, np.zeros(2), port)


def _cross_section(
    cross,
    road,
    span,
    near,
    far,
    blend,
    width,
    height,
    pavement,
    shift=0,
    reaches=(0, 0),
):
    point = np.array(cross.intersection(road).coords[0])
    along = np.subtract(*road.coords) / road.length
    across = along[::-1] * [1, -1]
    if (point - blend.rim) @ across < 0:
        across = -across
    if abs(np.subtract(*cross.coords) @ along) > width / 4:
        return
    top, tip, material = near
    bottom, back, tail, other, receiver = far
    high = top + (tip - top) * ((point - top) @ along / ((tip - top) @ along))
    low = bottom + (tail - bottom) * (
        (point - bottom) @ along / ((tail - bottom) @ along)
    )
    if (point - high) @ across < span / 2 + width or (
        low - point
    ) @ across < span / 2 + width * 0.9:
        return
    a = high + width * 0.6 * across
    b = low - width * 0.6 * across
    grade = np.clip(
        (height(low[None])[0] - blend.elevation) / ((b - a) @ across),
        -MAXIMUM_GRADE,
        MAXIMUM_GRADE,
    )
    gradient = grade * across
    if not np.isfinite(gradient).all():
        return
    blend = replace(blend, elevation=blend.elevation + shift)
    level = blend.elevation + (point - a) @ gradient
    lower = blend.elevation + (b - a) @ gradient
    road_panels = _road_panels(
        span,
        point,
        across,
        width,
        level,
        gradient,
        pavement,
        height,
        GRADE_LIMITS["service"],
        reaches,
    )
    if not road_panels:
        return
    edges = [
        _section(p, across, width)
        for p in (a, point - span / 2 * across, point + span / 2 * across, b)
    ]
    ramp = []
    for i, mat in [(0, material), (2, other)]:
        cuts = edges[i : i + 2]
        ramp.append(_panel(_strip(*cuts), cuts, level, mat, point, gradient))
    upper = _junction(
        np.array(blend.edge.coords),
        top,
        high,
        tip - high,
        width,
        edges[0],
        blend.elevation,
        material,
        height,
    )
    if upper is None:
        return
    ascent, landing = upper
    direction = (tail - low) / np.linalg.norm(tail - low)
    entry = low + direction * width * 0.75
    climb = next(
        _climb(
            entry, direction, np.linalg.norm(tail - entry), width, lower, other, height
        ),
        None,
    )
    if climb is None:
        return
    # Keep the last riser perpendicular to travel and leave a level
    # turn onto the receiving walk before fading into its native surface.
    outgoing = (receiver - back) / np.linalg.norm(receiver - back)
    if abs(outgoing @ direction) > 0.35 or (back - low) @ across < 0:
        return
    first = low - direction * (width * 0.52)
    end = low + direction * ((back - low) @ direction + width * 0.45)
    if (first - end) @ direction <= 0:
        return
    link = shapely.LineString([first, end])
    edge = _section(back + outgoing * width * 0.4, outgoing, width)
    rim = _section(back + outgoing * width * 0.85, outgoing, width)
    target = height(rim.mean(axis=0)[None])[0]
    if not np.isfinite(target) or target >= lower:
        return
    # Allow the receiving apron to absorb a small height difference
    # when two minimum risers need more fall than the centreline offers.
    if shift and lower - target < 0.20:
        if 0.20 - (lower - target) > MAXIMUM_GRADE * np.linalg.norm(rim[0] - edge[0]):
            return
        target = lower - 0.20
    count = min(
        max(2 if shift else 1, int(np.ceil((lower - target) / 0.2))),
        int((link.length - 0.05) / 0.27) + 1,
    )
    if count < 2 or count > GROUND_FLIGHT_LIMIT:
        return
    target = max(target, lower - count * 0.20)
    stair = fit_counted_stairway(link, width, (lower, target), count, other)
    if stair is None:
        return
    port = stair.ports[-1].edge
    # Cover the old outside corner where the bend moves beyond the last riser.
    bend = route_area(shapely.LineString([first, bottom, back]), width)
    curve = shapely.MultiPoint(
        [*port, *edge, *(port - width * direction)]
    ).convex_hull.union(bend, grid_size=1e-6)
    curve = curve.difference(stair.footprint, grid_size=1e-6).difference(
        _strip(edge, rim), grid_size=1e-6
    )
    if curve.geom_type != "Polygon" or not curve.boundary.buffer(3e-6).covers(
        shapely.MultiLineString([port, edge])
    ):
        return
    turn = _panel(curve, [port, edge], target, other, end, np.zeros(2), port)
    cuts = [stair.ports[0].edge, climb[0].ports[0].edge, edges[3]]
    area = shapely.MultiPoint(np.vstack(cuts)).convex_hull
    if not area.boundary.buffer(3e-6).covers(shapely.MultiLineString(cuts)):
        return
    opposite = _panel(
        area, cuts, lower, other, low, np.zeros(2), shapely.MultiLineString(cuts[:2])
    )
    exit_panel = _exit(edge, rim, target, other, outgoing, height)
    return [ascent, climb, (stair, (turn, exit_panel), link)], [
        landing,
        opposite,
        *ramp,
        *road_panels,
    ]


def _receivers(paths, far, back, width):
    for path, tags, size in paths:
        if path is far or size != width or not _eligible(tags):
            continue
        for i, j in ((0, 1), (-1, -2)):
            if np.linalg.norm(path.coords[i] - back) < 1e-6:
                yield path, np.array(path.coords[j])


def _courses(paths, blend):
    # Trace from the outlet of the landing to the next crossing path.
    for near, tags, width in paths:
        if not _eligible(tags) or abs(width - blend.edge.length) > 2e-6:
            continue
        for coords in (near.coords[:], near.coords[::-1]):
            if len(coords) < 3 or np.linalg.norm(coords[1] - blend.rim) > 2e-6:
                continue
            top, tip = np.array(coords[1:3])
            run = shapely.LineString([top, tip])
            for cross, props, w in paths:
                if (
                    w != width
                    or not _eligible(props)
                    or len(cross.coords) != 2
                    or cross is near
                ):
                    continue
                ends = np.array(cross.coords)
                if run.distance(shapely.Point(ends[1])) < run.distance(
                    shapely.Point(ends[0])
                ):
                    ends = ends[::-1]
                if (
                    run.distance(shapely.Point(ends[0])) > width / 2
                    or np.linalg.norm(top - ends[0]) > 3 * width
                ):
                    continue
                for far, attrs, span in paths:
                    if (
                        span != width
                        or not _eligible(attrs)
                        or far is cross
                        or far is near
                        or len(far.coords) < 3
                    ):
                        continue
                    for back, bottom, tail in (
                        np.array(far.coords[:3]),
                        np.array(far.coords[-3:][::-1]),
                    ):
                        if (
                            shapely.LineString([bottom, tail]).distance(
                                shapely.Point(ends[1])
                            )
                            > width / 2
                        ):
                            continue
                        receivers = list(_receivers(paths, far, back, width))
                        if len(receivers) != 1:
                            continue
                        receiver, target = receivers[0]
                        if np.linalg.norm(target - back) < width:
                            continue
                        yield (
                            (near, cross, far, receiver),
                            width,
                            (top, tip, path_material(tags)),
                            (bottom, back, tail, path_material(attrs), target),
                        )


def _rises(transitions, span):
    for p in transitions:
        points = np.linspace(*_section(p.start, p.direction, span), 17)
        yield (
            p.reach,
            p.terrain(points + p.direction * p.reach)
            - (p.elevation + (points - p.start) @ p.gradient),
        )


def _within_grade(transitions, span):
    return all(
        np.max(abs(rise)) <= GRADE_LIMITS["service"] * reach
        for reach, rise in _rises(transitions, span)
    )


def _level_shift(transitions, span):
    # Keep each receiving section at least as far out as before. Moving
    # the join inwards would leave a steep piece of road uncorrected.
    bound = 0.0
    limit = GRADE_LIMITS["service"]
    for reach, rise in _rises(transitions, span):
        if not np.isfinite(rise).all():
            return 0.0
        if rise.min() < -limit * reach:
            bound = min(bound, rise.min() + 0.95 * limit * reach)
    return bound


def _lower_turn(panels, side, shift, width, height):
    ramp, turn, exit_panel = panels[-3:]
    level = turn.elevation + shift
    slope = (level - ramp.elevation) / ramp.reach
    if abs(slope) > MAXIMUM_GRADE:
        return
    stair, entries, axis = side
    bottom = stair.ports[0].elevation
    count = int(np.ceil((level - bottom) / 0.20))
    if count < 2:
        return
    # Reuse the same ports and retain the original end margins.
    going = (axis.length - 0.06) / (count - 1)
    if going < 0.27:
        return
    stair = fit_counted_stairway(
        axis, width, (bottom, level), count, stair.material, minimum_going=going
    )
    if stair is None:
        return
    along = np.asarray(ramp.footprint.centroid.coords[0]) - ramp.start
    ramp = replace(ramp, gradient=along * (slope / np.linalg.norm(along)))
    turn = replace(turn, elevation=level)
    branch = stair, entries, axis
    if _fits_ground([branch], [turn, ramp], height):
        return (*panels[:-3], ramp, turn, exit_panel), branch


def _fits_ground(
    flights, added, height, *, cut=GROUND_LANDING_M, fill=GROUND_LANDING_M
):
    # Reject excessive retaining works on either edge, including the
    # corners of rest landings. The longer street approaches are checked
    # against the existing surface, including earlier road benches.
    for stair, _, _ in flights:
        for tread, z in zip(stair.treads, stair.heights, strict=True):
            levels = height(shapely.get_coordinates(tread))
            if (
                not np.isfinite(levels).all()
                or np.max(levels - z) > cut
                or np.max(z - levels) > fill
            ):
                return False
    for panel in [*added, *(p for _, ps, _ in flights for p in ps)]:
        if not panel.footprint.is_valid:
            return False
        xy = shapely.get_coordinates(panel.footprint.segmentize(0.25))
        z = height(xy)
        delta = panel.heights(np.c_[xy, z]) - z
        if not np.isfinite(delta).all() or -delta.min() > cut or delta.max() > fill:
            return False
    return True


def _profiles(cross, road, span, near, far, panels, side, width, height, pavement):
    args = cross, road, span, near, far, panels[-1], width, height, pavement
    original = _cross_section(*args)
    if not original:
        return
    transitions = original[1][-2:]
    shift = _level_shift(transitions, span)
    if shift:
        turn = _lower_turn(panels, side, shift, width, height)
        if turn:
            revised = _cross_section(*args, shift, tuple(p.reach for p in transitions))
            # Limit retained cuts on a lowered crossing to one walk width.
            # Preserve the fill limit and check both approach grades.
            if (
                revised
                and _fits_ground(*revised, height, cut=width)
                and _within_grade(revised[1][-2:], span)
            ):
                yield *revised, *turn
    if _fits_ground(*original, height):
        yield *original, panels, side


def _available(
    flights, added, pavement, domain, occupied, blend, paths, paths_used, width
):
    pieces = [p.footprint for p in added if p.material != "road"]
    road_pieces = [p.footprint for p in added if p.material == "road"]
    for f, ps, _ in flights:
        pieces.extend([f.footprint, *(p.footprint for p in ps)])
    if any(p.intersection(pavement).area > 1e-5 for p in pieces):
        return
    pieces.extend(road_pieces)
    pieces = shapely.set_precision(pieces, 1e-6)
    area = shapely.union_all(pieces, grid_size=1e-6)
    if (
        area.geom_type != "Polygon"
        or area.interiors
        or not domain.covers(area)
        or area.area < sum(p.area for p in pieces) - 1e-5
        or any(
            b is not blend.footprint and area.intersection(b).area > 1e-5
            for b in occupied
            if area.intersects(b)
        )
    ):
        return
    if any(
        other not in paths_used
        and other.dwithin(area, w / 2)
        and area.intersection(route_area(other, w))
        .difference(blend.edge.centroid.buffer(width))
        .area
        > 1e-5
        for other, _, w in paths
    ):
        return
    return area


def _reserve_junction(
    junction, spurs, cross, width, paths, pavement, domain, occupied, blend, height
):
    entry, links, kept, stairs, works, used = junction
    if not _fits_ground(stairs, works, height, cut=width, fill=MAX_RETAINED_M):
        return
    reserved = [
        *occupied,
        *(p.footprint for p in kept),
        *(p.footprint for _, ps, _ in links for p in ps),
        *(f.footprint for f, _, _ in links),
    ]

    def available(candidate):
        return _available(
            candidate,
            works,
            pavement,
            domain,
            reserved,
            blend,
            paths,
            (*used, cross),
            width,
        )

    extra = available(stairs)
    if extra is None:
        return
    _, walk, _ = used
    for i, access in enumerate(stairs):
        descent = terminal_descent(access, walk, width, height, paths, pavement)
        if not descent or not _fits_ground(descent[1:], [], height):
            continue
        updated, flight = descent
        candidate = [*stairs[:i], updated, *stairs[i + 1 :], flight]
        area = available(candidate)
        if area is not None:
            stairs, extra = candidate, area
    # Keep the terminal descent on the first arm. Replace only the
    # second arm and its local stair when both routes can reach the
    # next crossing on one grade.
    table, side, before, after, *verge = works
    for crossing in spurs[1:]:
        result = link_street(
            after,
            stairs[1],
            links[-1],
            walk,
            crossing,
            width,
            pavement,
            reserved,
            height,
            paths,
        )
        if result is None:
            continue
        receiver, outlet, panels, branch = result
        candidate = [stairs[0], outlet, *stairs[2:]]
        patches = [table, side, before, *verge, *panels]
        if not _fits_ground([outlet], panels, height, cut=width, fill=MAX_RETAINED_M):
            continue
        area = _available(
            candidate,
            patches,
            pavement,
            domain,
            reserved,
            blend,
            paths,
            (*used, cross, crossing, *branch),
            width,
        )
        if area is not None:
            stairs, works, extra = candidate, patches, area
            links = [*links[:-1], receiver]
            break
    return entry, [*links, *stairs], [*kept, *works], extra


def connected_crossings(accesses, benches, routes, pavement, domain, blockers, height):
    paths = []
    streets = []
    for geom, tags in routes:
        width = at_grade_width(tags)
        if not width:
            continue
        for line in shapely.get_parts(geom):
            if line.geom_type != "LineString" or not domain.intersects(line):
                continue
            if tags.get("class") == "path":
                paths.append((line, tags, width))
            elif (
                tags.get("class") == "service"
                and tags.get("foot") not in NON_PUBLIC
                and tags.get("access") not in NON_PUBLIC
                and len(line.coords) == 2
            ):
                streets.append((line, width))
    parts = [(f, ps, a) for f, ps, a, _ in accesses] + [
        side for *_, side in accesses if side
    ]
    occupied = [*blockers, *(f.footprint for f, _, _ in parts)]
    occupied.extend(p.footprint for _, ps, _ in parts for p in ps)
    for flight, panels, axis, side in accesses:
        blend = panels[-1]
        if side is None:
            yield flight, panels, axis
            continue
        for paths_used, width, near, far in _courses(paths, blend):
            _, cross, _, _ = paths_used
            matches = [(road, span) for road, span in streets if cross.crosses(road)]
            if len(matches) != 1:
                continue
            road, span = matches[0]
            vector = np.subtract(*road.coords) / road.length
            if any(
                np.linalg.norm(v) < width or abs(vector @ v) < 0.98 * np.linalg.norm(v)
                for v in (near[1] - near[0], far[2] - far[0])
            ):
                continue
            surface = WallGround.from_triangles(
                np.vstack([b.mesh.vertices[b.mesh.triangles] for b in benches])
            )

            def fitted(points, sampler=surface):
                z = sampler.heights(points)
                missing = ~np.isfinite(z)
                if missing.any():
                    z[missing] = height(points[missing])
                return z

            for flights, added, approach, branch in _profiles(
                cross, road, span, near, far, panels, side, width, fitted, pavement
            ):
                area = _available(
                    flights,
                    added,
                    pavement,
                    domain,
                    occupied,
                    blend,
                    paths,
                    paths_used,
                    width,
                )
                if area is None:
                    continue
                for outlet, spurs in receiving_walk(
                    flights[-1], paths_used, paths, width, pavement, fitted, occupied
                ):
                    extended = [*flights[:-1], *outlet]
                    if not _fits_ground(outlet, [], fitted):
                        continue
                    combined = _available(
                        extended,
                        added,
                        pavement,
                        domain,
                        occupied,
                        blend,
                        paths,
                        (*paths_used, *spurs),
                        width,
                    )
                    if combined is not None:
                        flights, area = extended, combined
                        junction = fit_junction(
                            branch,
                            flights,
                            added,
                            road,
                            spurs[0],
                            paths,
                            routes,
                            pavement,
                            fitted,
                        )
                        if junction:
                            extension = _reserve_junction(
                                junction,
                                spurs,
                                cross,
                                width,
                                paths,
                                pavement,
                                domain,
                                occupied,
                                blend,
                                fitted,
                            )
                            if extension:
                                branch, flights, added, extra = extension
                                area = area.union(extra)
                        break
                occupied.append(area)
                panels = (*approach[:-1], *added)
                yield branch
                yield from flights
                break
            else:
                continue
            break
        else:
            yield side
        yield flight, panels, axis
