"""Plan a shared grade through a crossing and both receiving walks."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import SOIL_MATERIALS, ground_route_source

from .crossing_approaches import (
    _MAXIMUM_SITES,
    _PAVEMENT,
    _WALK_OPTIONS,
    _approach_course,
    _bands,
    _close_pavement_contacts,
    _coverage,
    _interior_contact_gaps,
    _local_surfaces,
    _walk_surface,
)
from .junction_grade_constraints import junction_road_sections
from .passage_pavement import (
    MAXIMUM_GRADE,
    MINIMUM_END_CROSSFALL_REACH_M,
    PROFILE_REACH_M,
)
from .paved_walk_routes import _planned_courses, _planned_lines, find_paved_walk
from .pavement_crossing_fit import CORRECTION_REACH_WIDTHS, CROSSING_CROSSFALL
from .pavement_junction_fit import JUNCTION_BUDGET, _crossing_lattice, _rebuild_crossing
from .relative_walk_approaches import _clearance_radius
from .route_class import route_class
from .route_graph import NON_PUBLIC
from .walk_approach_grades import PASSAGE_WIDTH_M

_SHOULDER_M = 0.25
_ALIGNMENT_MARGIN_M = 0.03
_SWEEP_MARGIN_M = 0.007


@dataclass(frozen=True, slots=True)
class CrossingApproach:
    course: shapely.LineString
    terminal: shapely.Point
    width: float
    receiver: shapely.LineString | None = None


def _observed_footway(crossing, ends, routes):
    observed = {
        shapely.normalize(axis)
        for geometry, tags in routes
        if (not tags.get("id") or tags["id"] == crossing.source)
        and route_class(tags) == "path"
        and tags.get("foot") not in NON_PUBLIC
        and tags.get("access") not in NON_PUBLIC
        and geometry.dwithin(crossing.course, CONTACT_TOLERANCE_M)
        for axis in shapely.get_parts(geometry)
        if axis.geom_type == "LineString"
        and ground_route_source(axis, tags) == crossing.source
        and shapely.dwithin(axis, ends, CONTACT_TOLERANCE_M).all()
    }
    return next(iter(observed)) if len(observed) == 1 else None


def has_short_observed_approach(crossing, routes):
    ends = shapely.get_point(crossing.course, [0, -1])
    axis = _observed_footway(crossing, ends, routes)
    if axis is None:
        return False
    stations = shapely.line_locate_point(axis, ends)
    reach = MINIMUM_END_CROSSFALL_REACH_M + crossing.width / 2
    return min(stations.min(), axis.length - stations.max()) < reach


def observed_crossing_approaches(
    crossing, routes, *, include_terminals=False, receiver=None
):
    ends = shapely.get_point(crossing.course, [0, -1])
    axis = _observed_footway(crossing, ends, routes)
    if axis is None:
        return ()
    stations = shapely.line_locate_point(axis, ends)
    direction = np.sign(stations[1] - stations[0])
    reach = MINIMUM_END_CROSSFALL_REACH_M + crossing.width / 2
    outer = stations + [-direction * reach, direction * reach]
    if not direction or outer.min() < 0 or outer.max() > axis.length:
        return ()
    if include_terminals:
        terminals = np.array([0, axis.length])[:: int(direction)]
        outer = np.where(abs(terminals - stations) <= PROFILE_REACH_M, terminals, outer)
    if receiver is not None:
        # Join at the mapped node. The fitted surface profile can cut a shallow bend.
        point = axis.intersection(receiver.alignment)
        if point.geom_type != "Point" or point.is_empty:
            return ()
        contact = axis.project(point)
        if stations.min() <= contact <= stations.max():
            return ()
    pair = []
    for start, stop, port in zip(stations, outer, ends, strict=True):
        landing = None
        if receiver is not None and (contact - start) * (stop - start) > 0:
            # _corridor_path leaves half a width beyond the landing centre.
            stop = contact + np.sign(stop - start) * crossing.width / 2
            if not 0 <= stop <= axis.length:
                return ()
            course = receiver.course
            offset = course.project(point)
            reach = MINIMUM_END_CROSSFALL_REACH_M
            landing = substring(
                course, max(0, offset - reach), min(course.length, offset + reach)
            )
        pair.append(
            CrossingApproach(
                substring(axis, start, stop), port, crossing.width, landing
            )
        )
    return tuple(pair)


def crossing_link_courses(turns, transverse, crossing, routes, destinations):
    """Continue a junction arm through a crossing to another fitted footway."""
    ends = shapely.get_point(crossing.course, [0, -1])
    axis = _observed_footway(crossing, ends, routes)
    if axis is None or not axis.is_simple:
        return ()
    ports = shapely.get_point(transverse, [0, -1])
    if not shapely.dwithin(axis, ports, CONTACT_TOLERANCE_M).all():
        return ()
    left, right = shapely.line_locate_point(axis, ports)
    near, far = sorted(shapely.line_locate_point(axis, ends))
    reach = MINIMUM_END_CROSSFALL_REACH_M
    if 0 < near - max(left, right) <= reach:
        start, stop = far, min(axis.length, far + 2 * reach)
        tip = ports[0 if left > right else 1]
    elif 0 < min(left, right) - far <= reach:
        start, stop = near, max(0, near - 2 * reach)
        tip = ports[0 if left < right else 1]
    else:
        return ()
    if start == stop:
        return ()
    extension = substring(axis, start, stop)
    contacts = [
        point
        for line in destinations
        for point in shapely.get_parts(extension.intersection(line))
        if point.geom_type == "Point"
    ]
    if not contacts:
        return ()
    contact = min(contacts, key=extension.project)
    turn = min(turns, key=lambda line: shapely.get_point(line, -1).distance(tip))
    if not shapely.get_point(turn, -1).dwithin(tip, CONTACT_TOLERANCE_M):
        return ()
    tail = substring(axis, axis.project(tip), axis.project(contact))
    if tip.equals(ports[0]):
        transverse = transverse.reverse()
    courses = tuple(
        shapely.LineString([*list(line.coords)[:-1], *tail.coords]).simplify(
            CONTACT_TOLERANCE_M
        )
        for line in (turn, transverse)
    )
    return courses if all(line.is_simple for line in courses) else ()


@dataclass(frozen=True, slots=True)
class CrossingCorridor:
    path: shapely.LineString
    area: shapely.Geometry
    mesh: Mesh
    local: dict
    carriageways: tuple
    bands: tuple
    passage_width: float

    def fit(self, drainage=(), *, surface_grade=None, turning=False):
        along, across = MAXIMUM_GRADE - 1e-5, CROSSING_CROSSFALL - 2e-5
        if turning:
            # Rotating a step mixes the longitudinal and transverse gradients.
            # Allow the sweep margin of lateral drift over a half-width step.
            sine = _SWEEP_MARGIN_M / (self.passage_width / 2)
            along, across = along - sine * across, across - sine * along
        return _rebuild_crossing(
            self.mesh,
            self.area,
            self.local,
            self.carriageways,
            shapely.Polygon(),
            self.bands,
            (along, across),
            2 * _SHOULDER_M,
            None,
            drainage=drainage,
            retessellate=True,
            surface_grade=surface_grade,
        )

    def joins(self, crossing, surfaces):
        return supports_crossing(crossing, self.path, surfaces, self.passage_width)


def supports_crossing(crossing, path, surfaces, width, *, additional=()):
    surface, domain = _walk_surface(crossing, (path,), surfaces, additional=additional)
    return (
        find_paved_walk(
            surface,
            domain,
            path.coords[0],
            path.coords[-1],
            guides=(path,),
            allow_detours=not additional,
            **(_WALK_OPTIONS | {"width": width}),
        )
        is not None
    )


def _corridor_path(crossing, approaches, surfaces, keep_landing_ports):
    legs = tuple(map(_approach_course, approaches))
    guides = (crossing.course, *legs)
    ends = tuple(
        line.interpolate(line.length - item.width / 2).coords[0]
        for line, item in zip(legs, approaches, strict=True)
    )
    _, permitted = _walk_surface(crossing, guides, surfaces)
    core = permitted.buffer(CONTACT_TOLERANCE_M).buffer(
        -_clearance_radius(PASSAGE_WIDTH_M)
    )
    crossing_xy = shapely.get_coordinates(crossing.course)
    if np.linalg.norm(ends[0] - crossing_xy[-1]) < np.linalg.norm(
        ends[0] - crossing_xy[0]
    ):
        crossing_xy = crossing_xy[::-1]
    joined = shapely.LineString([ends[0], *crossing_xy, ends[-1]])
    if not keep_landing_ports:
        joined = joined.simplify(PASSAGE_WIDTH_M / 8)
    if core.covers(joined):
        return joined
    alternatives = _planned_courses(
        _planned_lines(guides, _MAXIMUM_SITES), core, ends, PASSAGE_WIDTH_M
    )
    return alternatives[0] if alternatives else None


def plan_crossing_corridor(
    crossing,
    approaches,
    routes,
    surfaces,
    extent,
    reserved,
    *,
    keep_landing_ports=False,
    receiver_reservations=None,
):
    if len(approaches) != 2 or any(
        item.width <= PASSAGE_WIDTH_M for item in approaches
    ):
        return None
    half_width = max(item.width for item in approaches) / 2
    spacing = half_width + PASSAGE_WIDTH_M / 4
    if (
        sum(item.course.length for item in approaches)
        > spacing * JUNCTION_BUDGET.max_vertices
    ):
        return None
    path = _corridor_path(crossing, approaches, surfaces, keep_landing_ports)
    if path is None:
        return None
    raw = shapely.union_all(
        [
            crossing.course.buffer(4 * PASSAGE_WIDTH_M),
            path.buffer(half_width + _ALIGNMENT_MARGIN_M),
            *(item.course.buffer(item.width / 2 + _SHOULDER_M) for item in approaches),
        ]
    )
    corridor = _plan_corridor(
        path,
        raw,
        spacing,
        crossing.span.centroid,
        routes,
        surfaces,
        extent,
        reserved,
        receiver_reservations,
    )
    if corridor is None:
        return None
    for item in approaches:
        if not isinstance(item, CrossingApproach) or item.receiver is None:
            continue
        radius = _clearance_radius(PASSAGE_WIDTH_M) + _SWEEP_MARGIN_M
        corridor = replace(
            corridor, bands=corridor.bands + _bands(item.receiver, radius)
        )
    return corridor


def _plan_corridor(
    path,
    raw,
    spacing,
    centre,
    routes,
    surfaces,
    extent,
    reserved,
    receiver_reservations=None,
    *,
    passage_width=PASSAGE_WIDTH_M,
):
    if raw.area > spacing**2 * JUNCTION_BUDGET.max_vertices or not extent.covers(raw):
        return None
    if (
        receiver_reservations is not None
        and raw.intersection(receiver_reservations).area > CONTACT_TOLERANCE_M**2
    ):
        return None
    local = _local_surfaces(surfaces, raw, (*_PAVEMENT, *SOIL_MATERIALS))
    cover = _coverage(local)
    walking = _close_pavement_contacts(cover)
    supported = shapely.union_all(
        [walking, cover["road"], *(cover[name] for name in SOIL_MATERIALS)],
        grid_size=CONTACT_TOLERANCE_M / 2,
    )
    supported = shapely.union_all(
        [supported, *(gap for _, gap in _interior_contact_gaps(supported))]
    )
    area = (
        raw.intersection(supported, grid_size=CONTACT_TOLERANCE_M / 2)
        .buffer(0)
        .difference(reserved.buffer(0), grid_size=CONTACT_TOLERANCE_M / 2)
        .buffer(0)
        .simplify(CONTACT_TOLERANCE_M / 2)
    )
    bands = _bands(
        path, _clearance_radius(passage_width) + _SWEEP_MARGIN_M, segments=16
    )
    breaks = (
        *(region.boundary for region, _ in bands),
        walking.intersection(area).simplify(CONTACT_TOLERANCE_M / 2).boundary,
        cover["road"].intersection(area).simplify(CONTACT_TOLERANCE_M / 2).boundary,
    )
    mesh = _crossing_lattice(
        area,
        local,
        breaks,
        spacing,
        boundary_noding_m=spacing / 20,
        origin=shapely.get_coordinates(centre)[0],
    )
    if mesh is None:
        return None
    carriageways = tuple(
        junction_road_sections(routes, lambda xy: xy, area, cover["road"])
    )
    return CrossingCorridor(path, area, mesh, local, carriageways, bands, passage_width)


def refuge_courses(crossings, routes, service_walks=()):
    """Pair adjacent marked spans on one continuous public path."""
    groups = {}
    for index, item in enumerate(crossings):
        if item.marked and item.connected_course is None and not item.landings:
            groups.setdefault(item.source, []).append(index)
    for group in groups.values():
        if len(group) < 2:
            continue
        spans = {}
        for index in group:
            item = crossings[index]
            ends = shapely.get_point(item.course, [0, -1])
            axis = _observed_footway(item, ends, routes)
            if axis is None or not axis.is_simple:
                continue
            near, far = sorted(shapely.line_locate_point(axis, ends))
            spans.setdefault(axis, []).append((near, far, index))
        for axis, stations in spans.items():
            for (start, inner, i), (outer, stop, j) in pairwise(sorted(stations)):
                first, second = crossings[i], crossings[j]
                if first.road == second.road or not (
                    0 < outer - inner <= MINIMUM_END_CROSSFALL_REACH_M
                ):
                    continue
                # A service access sharing an end cap cannot be graded independently.
                reach = min(first.width, second.width) / 2
                low, high = start, stop
                for walk, _ in service_walks:
                    ends = shapely.get_point(walk, [0, -1])
                    if not shapely.dwithin(axis, ends, CONTACT_TOLERANCE_M).all():
                        continue
                    left, right = sorted(shapely.line_locate_point(axis, ends))
                    if not (abs(right - start) <= reach or abs(left - stop) <= reach):
                        continue
                    if (
                        substring(axis, left, right)
                        .buffer(CONTACT_TOLERANCE_M)
                        .covers(walk)
                    ):
                        low, high = min(low, left), max(high, right)
                path = substring(axis, low, high).simplify(CONTACT_TOLERANCE_M)
                if path.buffer(CONTACT_TOLERANCE_M).covers(
                    first.course.union(second.course)
                ):
                    yield i, j, path


def refuge_links(crossings, pairs, routes, covered_sources):
    """Continue a fitted refuge along a public branch to its next crossing."""
    reach = MINIMUM_END_CROSSFALL_REACH_M
    for i, j, path in pairs:
        first, second = crossings[i], crossings[j]
        if first.connected_course != path or second.connected_course != path:
            continue
        ends = shapely.get_point(path, [0, -1])
        axis = _observed_footway(first, ends, routes)
        if axis is None:
            continue
        stations = shapely.line_locate_point(axis, ends)
        for k, other in enumerate(crossings):
            if crossings[i].connected_course != path:
                break
            if (
                other.marked
                or other.landings
                or other.source in covered_sources
                or not other.course.dwithin(path, reach)
                or (
                    other.connected_course is not None
                    and not other.connected_course.equals(other.course)
                )
            ):
                continue
            ports = shapely.get_point(other.course, [0, -1])
            branch = _observed_footway(other, ports, routes)
            if branch is None or not branch.is_simple or branch == axis:
                continue
            for leg in (branch, branch.reverse()):
                node = shapely.get_point(leg, 0)
                if not axis.dwithin(node, CONTACT_TOLERANCE_M):
                    continue
                turn = axis.project(node)
                offsets = stations - turn
                if offsets[0] * offsets[1] <= 0 or min(abs(offsets)) > reach:
                    continue
                near, far = sorted(shapely.line_locate_point(leg, ports))
                if near > reach:
                    continue
                before = substring(axis, stations[np.argmax(abs(offsets))], turn)
                runout = min(reach, CORRECTION_REACH_WIDTHS * other.width)
                after = substring(leg, 0, min(far + runout, leg.length))
                line = shapely.LineString([*before.coords, *after.coords[1:]])
                if line.is_simple:
                    yield (i, j, k), line.simplify(_ALIGNMENT_MARGIN_M)


def divided_crossing_courses(start, crossings, routes, receivers, *, leading=None):
    """Follow a public footway across two carriageways to its next junction."""
    reach = MINIMUM_END_CROSSFALL_REACH_M
    available = [
        (i, item)
        for i, item in enumerate(crossings)
        if item.marked and not item.requires_grade_fit and item.connected_course is None
    ]
    approaches = available if leading is None else enumerate(leading)
    for i, first in approaches:
        if not start.dwithin(first.course, reach):
            continue
        ends = shapely.get_point(first.course, [0, -1])
        axis = _observed_footway(first, ends, routes)
        if axis is None or not start.dwithin(axis, CONTACT_TOLERANCE_M):
            continue
        if axis.project(start) > axis.project(first.course.centroid):
            axis = axis.reverse()
        origin = axis.project(start)
        near, inner = sorted(shapely.line_locate_point(axis, ends))
        if not 0 < near - origin <= reach:
            continue
        for j, second in available:
            if first.road == second.road or first.source != second.source:
                continue
            ports = shapely.get_point(second.course, [0, -1])
            if not shapely.dwithin(axis, ports, CONTACT_TOLERANCE_M).all():
                continue
            outer, far = sorted(shapely.line_locate_point(axis, ports))
            if not 0 < outer - inner <= reach or far >= axis.length:
                continue
            landing = substring(axis, far, min(far + reach, axis.length))
            contacts = [
                point
                for receiver in receivers.geometries[receivers.query(landing)]
                for point in shapely.get_parts(landing.intersection(receiver))
                if point.geom_type == "Point"
                and landing.project(point) > CONTACT_TOLERANCE_M
            ]
            if not contacts:
                continue
            stop = far + min(map(landing.project, contacts))
            path = substring(axis, origin, stop).simplify(CONTACT_TOLERANCE_M)
            if path.is_simple and path.buffer(CONTACT_TOLERANCE_M).covers(
                first.course.union(second.course)
            ):
                yield i, j, path


def _frontage_turns(path, receivers, buildings):
    """Choose the next observed vertex on a public arm approaching a building."""
    reach = MINIMUM_END_CROSSFALL_REACH_M
    node = shapely.get_point(path, -1)
    options = {}
    for index in receivers.query(node, "dwithin", distance=CONTACT_TOLERANCE_M):
        line = receivers.geometries[index]
        station = line.project(node)
        for stop in (0, line.length):
            if abs(stop - station) <= CONTACT_TOLERANCE_M:
                continue
            arm = substring(line, station, stop)
            point = shapely.get_point(arm, 1)
            if not CONTACT_TOLERANCE_M < point.distance(node) <= 2 * reach:
                continue
            for k in buildings.query(point, "dwithin", distance=reach):
                wall = buildings.geometries[k]
                if wall.distance(point) >= wall.distance(node):
                    continue
                extended = shapely.LineString([*path.coords, point])
                if extended.is_simple:
                    options[extended] = min(
                        options.get(extended, reach), wall.distance(point)
                    )
    yield from sorted(
        options, key=lambda line: (options[line], line.length, line.coords[-1])
    )


def crossing_chains(start, crossings, joint_crossings, routes, receivers, buildings):
    """Try the full route to a frontage before retaining the first refuge alone."""
    for i, j, path in divided_crossing_courses(start, crossings, routes, receivers):
        node = shapely.get_point(path, -1)
        for k, h, extension in divided_crossing_courses(
            node, crossings, routes, receivers, leading=joint_crossings
        ):
            if h in (i, j) or crossings[h].road in joint_crossings[k].additional_roads:
                continue
            for turn in _frontage_turns(extension, receivers, buildings):
                combined = shapely.LineString([*path.coords, *list(turn.coords)[1:]])
                if combined.is_simple:
                    yield (
                        ((i, j, path), (len(crossings), h, turn)),
                        combined,
                        joint_crossings[k],
                    )
        yield ((i, j, path),), path, None


def plan_joint_crossing(crossing, routes, surfaces, extent, reserved):
    """Fit a continuous walking strip across the road axes with a fixed rim."""
    path = crossing.course
    corridor = _plan_corridor(
        path,
        path.buffer(crossing.width),
        crossing.width / 2 + PASSAGE_WIDTH_M / 4,
        crossing.span.centroid,
        routes,
        surfaces,
        extent,
        reserved,
        passage_width=max(PASSAGE_WIDTH_M, crossing.width / 2)
        if not crossing.additional_roads
        else PASSAGE_WIDTH_M,
    )
    if corridor is None:
        return None
    contacts = {
        axis.intersection(crossing.span)
        for axis, *_ in corridor.carriageways
        if axis.crosses(crossing.span)
    }
    if crossing.embedded_service_contact is not None:
        contacts = {
            point
            for point in contacts
            if not point.dwithin(crossing.embedded_service_contact, CONTACT_TOLERANCE_M)
        }
    return corridor if len(contacts) == 1 + len(crossing.additional_roads) else None


def plan_divided_crossing(
    first,
    second,
    path,
    routes,
    surfaces,
    extent,
    reserved,
    *,
    passage_width=PASSAGE_WIDTH_M,
    include_approaches=False,
    branch=None,
):
    """Fit the refuge, both roads and the landings in a single height field."""
    if branch is not None:
        return _plan_corridor(
            path,
            path.buffer(CORRECTION_REACH_WIDTHS * branch.width),
            branch.width / 2 + PASSAGE_WIDTH_M / 4,
            branch.span.centroid,
            routes,
            surfaces,
            extent,
            reserved,
            passage_width=passage_width,
        )
    half_width = max(first.width, second.width) / 2
    middle = substring(
        path,
        min(path.project(point) for point in shapely.get_point(first.course, [0, -1])),
        max(path.project(point) for point in shapely.get_point(second.course, [0, -1])),
    )
    if include_approaches:
        middle = path
    raw = middle.buffer(4 * PASSAGE_WIDTH_M).union(
        path.buffer(half_width + _SHOULDER_M)
    )
    return _plan_corridor(
        path,
        raw,
        half_width + PASSAGE_WIDTH_M / 4,
        first.span.centroid,
        routes,
        surfaces,
        extent,
        reserved,
        passage_width=passage_width,
    )
