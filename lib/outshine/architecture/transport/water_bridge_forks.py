"""Fit a river bridge end carried by two directed roads on another layer."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import split, substring

from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import route_area

from .bridge_approaches import DESIGN_TIE_IN_M, road_tie_in
from .bridge_junctions import patch_mesh
from .bridge_lane_layout import network_lane_paint
from .bridge_passages import GRADE_CHANGE_PER_M
from .bridges import pier_positions
from .deck_clearance import SLAB_DEPTH
from .road_bridge_coupling import fit_coupled_bridgeheads
from .road_bridges import _lower_routes
from .road_grades import GRADE_LIMITS, carriageway_width
from .road_surface_constraints import bridge_surface_problem, longitudinal_profile
from .route_tiles import geography
from .stacked_bridge_approaches import _retaining_wall, shore_ground
from .stacked_bridge_feeders import BridgeFeeder, _tie_edge
from .stacked_bridge_ramps import _ramp_supports
from .surface import close_surface

CONTACT_M = 3e-6
FIT_SPACING_M = 2.5


@dataclass(frozen=True, slots=True)
class _Course:
    axis: shapely.LineString
    tags: dict

    @property
    def width(self):
        return carriageway_width(self.tags)

    @property
    def grade(self):
        return GRADE_LIMITS[self.tags["class"]]

    @property
    def area(self):
        return route_area(self.axis, self.width)


def _bridge_paths(graph):
    ends = defaultdict(list)
    for path in graph.bridge_road_paths:
        if (
            path.attributes.domain[2] != "bridge"
            or path.attributes.kind not in GRADE_LIMITS
        ):
            continue
        for nodes in (path.nodes, path.nodes[::-1]):
            ends[nodes[0]].append((nodes, dict(path.attributes.tags)))
    return ends


def _course(source, path):
    nodes, tags = path
    return _Course(
        shapely.LineString(
            source.metric(*np.asarray([geography(n.point) for n in nodes]).T)
        ),
        tags,
    )


def _paired_courses(source, crossing, joints, ends):
    (first, second) = joints
    if len(ends[first.upper]) != 1 or first.lower != second.lower:
        return None
    main = _course(source, ends[first.upper][0])
    if not crossing.pavement.buffer(CONTACT_M).covers(
        shapely.Point(main.axis.coords[0])
    ):
        return None
    ground = source.road_bridge_context[0]
    arms = []
    for joint in joints:
        matched = [
            row for row in ends[joint.lower] if row[0][1].point == joint.lower_next
        ]
        if len(matched) != 1:
            return None
        arm = _course(source, matched[0])
        tip = tuple(np.round(arm.axis.coords[-1], 6))
        approach = ground.get((joint.lower.domain[1], tip))
        if approach is None or approach.road is None:
            return None
        if not crossing.footprint.buffer(CONTACT_M).covers(arm.axis):
            return None
        if not np.allclose(
            arm.axis.coords[-1], approach.points[0], atol=CONTACT_M, rtol=0
        ):
            return None
        arms.append((arm, shapely.LineString(approach.points)))
    return main, tuple(arms)


def _ground_courses(approaches, ground_roads):
    ends = shapely.points([axis.coords[-1] for axis in approaches])
    surface, ties = [], []
    for axis, tags in ground_roads:
        if tags["class"] not in GRADE_LIMITS or any(
            axis.equals(tail) for tail in approaches
        ):
            continue
        touches = shapely.dwithin(
            shapely.points([axis.coords[0], axis.coords[-1]]), ends[:, None], CONTACT_M
        )
        connected = touches.any(axis=0)
        if not connected.any():
            continue
        if connected.all():
            surface.append(_Course(axis, tags))
            continue
        axis = axis if connected[0] else axis.reverse()
        joined = road_tie_in(axis, carriageway_width(tags), DESIGN_TIE_IN_M)
        if joined is None:
            return (), ()
        course = _Course(joined, tags)
        surface.append(course)
        ties.append(course)
    return tuple(surface), tuple(ties)


def _split_footprint(crossing, axis, reach):
    point = shapely.get_coordinates(axis.interpolate(reach))[0]
    side = crossing.span.direction[::-1] * [1, -1]
    low, high = np.asarray(crossing.footprint.bounds).reshape(2, 2)
    radius = np.linalg.norm(high - low)
    divider = shapely.LineString([point - radius * side, point + radius * side])
    components = shapely.get_parts(split(crossing.footprint, divider))
    if len(components) != 2:
        return None
    end = shapely.Point(axis.coords[0])
    fingers = [part for part in components if part.covers(end)]
    if len(fingers) != 1:
        return None
    bank = fingers[0]
    retained = next(part for part in components if part is not bank)
    seam = shapely.line_merge(bank.boundary.intersection(retained.boundary))
    if seam.geom_type != "LineString" or seam.length < CONTACT_M:
        return None
    return bank, retained, seam


def _at_grade_features(source):
    for name, geometry, tags in source.viaduct_context:
        if (
            name == "transportation"
            and geometry.geom_type.endswith("LineString")
            and not tags.get("brunnel")
            and not tags.get("layer", 0)
        ):
            yield from ((part, tags) for part in shapely.get_parts(geometry))


def _fit_fork(
    source,
    crossing,
    deck,
    courses,
    tails,
    seats,
    roads,
    water,
    vertices,
    quads,
    reserved,
):
    bank, retained, seam = deck
    main, *arms = courses
    local = polygonal_area(
        shapely.union_all([bank, *(course.area for course in courses)], grid_size=1e-6)
    )
    footprint = polygonal_area(local.difference(retained, grid_size=1e-6))
    if (
        footprint.geom_type != "Polygon"
        or footprint.difference(bank.buffer(CONTACT_M)).intersection(reserved).area
        > 1e-6
    ):
        return None
    gates = tuple(_tie_edge(course.axis, course.width) for course in seats)
    if any(
        gate.difference(footprint.boundary.buffer(CONTACT_M)).length > CONTACT_M
        for gate in gates
    ):
        return None
    ground_zone = shapely.union_all(
        [
            route_area(tail, arm.width)
            for tail, arm in zip(tails, arms[: len(tails)], strict=True)
        ]
        + [course.area for course in arms[len(tails) :]]
    )
    below = tuple(
        _lower_routes(
            bank.intersection(footprint),
            [shapely.Point(tail.coords[0]) for tail in tails],
            tails,
            roads,
            landings=tuple(
                (shapely.Point(tail.coords[-1]), ground_zone) for tail in tails
            ),
        )
    )
    if not any(
        height >= 4.8 and all(area.intersects(arm.axis) for arm in arms[: len(tails)])
        for area, height, _ in below
    ):
        return None
    clearance = shapely.union_all([area for area, _, _ in below])
    ground = shore_ground(source, footprint, vertices, quads)
    contact = np.asarray(main.axis.coords[0])
    breaks = (*gates, seam, *(area.boundary for area, _, _ in below))
    wet = polygonal_area(footprint.intersection(water))
    floors = ()
    if wet.area > 1e-6:
        floor = patch_mesh(
            wet,
            lambda xy: crossing.span.height(xy) - SLAB_DEPTH,
            contact,
            FIT_SPACING_M,
        )
        floors = ((floor, wet, 0.0),)

    def height(xy):
        z = ground.height(xy) + 0.025
        on_seam = shapely.dwithin(shapely.points(xy), seam, CONTACT_M)
        z[on_seam] = crossing.span.height(xy[on_seam])
        return z

    seed = patch_mesh(footprint, height, contact, FIT_SPACING_M, breaks=breaks)
    axes = tuple(course.axis for course in courses)
    grades = np.asarray([course.grade for course in courses])
    problem = bridge_surface_problem(
        seed,
        axes,
        grades,
        (*gates, seam),
        below,
        (),
        ground,
        source,
        clearance_floors=floors,
        locked_contacts=(seam,),
    )
    if problem is None:
        return None
    fitted = fit_coupled_bridgeheads(
        (
            (
                longitudinal_profile(problem, axes),
                gates,
                tuple(course.axis for course in seats),
                float(grades.min()),
            ),
        ),
        ground,
        shapely.union_all([reserved, clearance]),
    )
    if fitted is None:
        return None
    (top,), aprons = fitted
    pavement = polygonal_area(
        shapely.union_all(
            [crossing.pavement, *(course.area for course in courses)]
        ).intersection(footprint)
    )
    walks = shapely.union_all(
        [part.intersection(footprint) for part in crossing.path_areas]
    ).difference(pavement)
    earth = polygonal_area(ground_zone.intersection(footprint).difference(clearance))
    supports = []
    for xy, width, lateral in pier_positions(crossing):
        line = shapely.LineString(
            [xy - 0.22 * width * lateral, xy + 0.22 * width * lateral]
        )
        pier = line.buffer(min(2.0, 0.065 * width))
        if (
            footprint.covers(pier)
            and wet.covers(pier)
            and not clearance.intersects(pier)
        ):
            supports.append((xy, pier))
    supports.extend(
        (p, column)
        for p, column in _ramp_supports(
            source, main.axis, footprint, earth, below, None
        )
        if not wet.intersects(column)
    )
    paint = network_lane_paint(
        ((course.axis, course.tags, course.width) for course in courses),
        pavement,
        edge_lines=True,
    )
    kept = replace(
        crossing,
        footprint=retained,
        pavement=crossing.pavement.intersection(retained),
        bank_contact=shapely.union_all([crossing.bank_contact, seam]),
        pier_layout_width_m=(
            crossing.pier_layout_width_m
            if crossing.pier_layout_width_m is not None
            else crossing.footprint.area / crossing.span.length
        ),
    )
    feeder = BridgeFeeder(
        footprint,
        pavement,
        earth,
        (*gates, seam),
        top,
        close_surface(top, SLAB_DEPTH),
        _retaining_wall(top, earth, ground),
        source_layer=crossing.layer,
        supports=tuple(supports),
        walks=walks,
        replaced_surface=bank,
        relayered_axes=tuple(
            (course.tags.get("layer", 0), course.axis) for course in courses
        ),
        road_paint=paint,
        seed=seed,
        axes=axes,
        grades=grades,
        lower_routes=below,
    )
    return kept, feeder, aprons


def fit_water_bridge_forks(source, crossings, vertices, quads, water, reserved):
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None or not crossings:
        return crossings, (), ()
    junctions = defaultdict(list)
    for joint in graph.bridge_joints:
        junctions[joint.upper].append(joint)
    paired = [tuple(joints) for joints in junctions.values() if len(joints) == 2]
    if not paired:
        return crossings, (), ()
    ends = _bridge_paths(graph)
    roads = tuple(_at_grade_features(source))
    revised, feeders, aprons = [], [], []
    for crossing in crossings:
        if (
            crossing.axis is not None
            or crossing.outline_id is None
            or crossing.cantilever is not None
            or crossing.steps is not None
            or crossing.requires_bank_fit
            or crossing.pavement.is_empty
        ):
            revised.append(crossing)
            continue
        for pair in paired:
            if pair[0].upper.domain[1] != crossing.layer:
                continue
            tagged = _paired_courses(source, crossing, pair, ends)
            if tagged is None:
                continue
            main, arms = tagged
            tails = tuple(tail for _, tail in arms)
            ground, seats = _ground_courses(tails, roads)
            if len(seats) < 2:
                continue
            branches = tuple(
                replace(
                    arm,
                    axis=shapely.LineString([*arm.axis.coords, *list(tail.coords)[1:]]),
                )
                for arm, tail in arms
            )
            transition = main.grade / GRADE_CHANGE_PER_M
            reach = DESIGN_TIE_IN_M + 1.5 * transition
            if reach + main.width >= main.axis.length:
                continue
            deck = _split_footprint(crossing, main.axis, reach)
            if deck is None:
                continue
            stem = replace(main, axis=substring(main.axis, 0, reach).reverse())
            if isinstance(water, tuple):
                water = shapely.union_all(water)
            try:
                fitted = _fit_fork(
                    source,
                    crossing,
                    deck,
                    (stem, *branches, *ground),
                    tails,
                    seats,
                    roads,
                    water,
                    vertices,
                    quads,
                    reserved,
                )
            except (ValueError, shapely.GEOSException):
                continue
            if fitted is None:
                continue
            crossing, feeder, banks = fitted
            feeders.append(feeder)
            aprons.extend(banks)
            reserved = shapely.union_all(
                [reserved, feeder.footprint, *(b.footprint for b in banks)]
            )
        revised.append(crossing)
    return tuple(revised), tuple(feeders), tuple(aprons)
