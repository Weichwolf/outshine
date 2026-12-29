"""Find pedestrian links from a crossing landing to distinct pavement."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import projected_union
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)

from .ground_crosswalks import GroundCrosswalk
from .hillside_walks import (
    TurningSpace,
    departure_apron,
    hillside_course,
    landing_seams,
    turning_floor,
    walk_axes,
)
from .passage_pavement import MINIMUM_END_CROSSFALL_REACH_M
from .paved_walk_routes import PavedWalkSurface, find_paved_walk, sparse_walk_sites
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .pavement_junction_fit import JUNCTION_BUDGET
from .pavement_links import LINK_SPACING_M
from .relative_walk_approaches import ROUND_SEGMENTS, _clearance_radius
from .road_grade_contacts import pavement_edge_profile, profile_grade, surface_index
from .route_class import route_class
from .route_graph import _attributes
from .walk_approach_grades import PASSAGE_WIDTH_M

LINK_WIDTH_M = 1.05 * PASSAGE_WIDTH_M
_SEAT_SPACING_M = PASSAGE_WIDTH_M / 4
LINK_REACH_M = PASSAGE_WIDTH_M * np.sqrt(JUNCTION_BUDGET.max_vertices) / 2
_SEAT_TRIALS = 14
_AZIMUTH = np.arange(32) * np.pi / 16 - np.pi
_BEARINGS = np.stack((np.cos(_AZIMUTH), np.sin(_AZIMUTH)), axis=-1)


@dataclass(frozen=True, slots=True)
class PavementLinkLayout:
    course: shapely.LineString
    traversal: shapely.LineString
    footprint: shapely.Polygon
    receiving_area: shapely.Geometry | None = None
    landing: TurningSpace | None = None
    departure: shapely.LineString | None = None
    destination: GroundCrosswalk | None = None
    grading_area: shapely.Geometry | None = None


def restricted_walk_pavement(routes):
    return shapely.union_all(
        [
            route_area(line, width)
            for line, tags in routes
            if route_class(tags) == "path"
            and (width := at_grade_width(tags)) is not None
            and "walk" not in _attributes(tuple(tags.items())).public_modes
        ]
    )


def _surface_mesh(panels):
    xyz = np.concatenate(panels).reshape(-1, 3)
    return Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))


def _receiver_seats(receiver, centre, pavement, origin):
    lo, hi = np.asarray(receiver.bounds).reshape(2, 2)
    east, north = (
        np.arange(a, b, _SEAT_SPACING_M) for a, b in zip(lo, hi, strict=True)
    )
    if east.size * north.size > JUNCTION_BUDGET.max_vertices:
        local = shapely.transform(receiver, lambda xy: xy - lo)
        sampled = sparse_walk_sites(
            local,
            np.zeros(2, dtype=int),
            np.array([east.size, north.size]) - 1,
            _SEAT_SPACING_M,
            JUNCTION_BUDGET.max_vertices,
        )
        if sampled is None:
            return ()
        centres = sampled[1] + lo
    else:
        centres = np.stack(np.meshgrid(east, north), axis=-1).reshape(-1, 2)
        centres = centres[shapely.intersects_xy(receiver, *centres.T)]
    tail = centres[:, None, :] + LINK_WIDTH_M / 2 * _BEARINGS[None, :, :]
    centre_index, bearing = np.nonzero(
        shapely.intersects_xy(receiver, *np.moveaxis(tail, -1, 0))
    )
    points, bearings, tails = (
        centres[centre_index],
        _BEARINGS[bearing],
        tail[centre_index, bearing],
    )
    lateral = bearings[:, ::-1] * [-1, 1]
    ends = points[:, None] + LINK_WIDTH_M * np.array([[-0.5], [0.5]]) * lateral[:, None]
    sample = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    elevations = sample(ends.reshape(-1, 2)).reshape(-1, 2)
    # Leave incomplete endpoint samples to the exact edge profile below.
    known = np.isfinite(elevations).all(axis=1)
    rise = abs(elevations[known, 1] - elevations[known, 0])
    possible = ~known
    possible[known] = (
        rise <= LINK_WIDTH_M * CROSSING_CROSSFALL + 2 * CONTACT_TOLERANCE_M
    )
    seams = shapely.linestrings(ends[possible])
    index = surface_index(pavement)
    seats = []
    for point, axis, tail, seam in zip(
        points[possible], bearings[possible], tails[possible], seams, strict=True
    ):
        profile = pavement_edge_profile(pavement, index, seam)
        if profile is None or profile_grade(profile) > CROSSING_CROSSFALL:
            continue
        for reach in PASSAGE_WIDTH_M * np.array([0.4375, 0.6875, 1.0]):
            lead = point - reach * axis
            if centre.covers(shapely.LineString([lead, point, tail])):
                seats.append(
                    (np.linalg.norm(point - origin), *point, *axis, lead, tail)
                )
    seats.sort(key=lambda item: item[:5])
    return seats


def _link_path(flat, available, centre, start, finish, width):
    path = find_paved_walk(
        flat,
        available,
        start,
        finish,
        width=width,
        maximum_grade=0,
        maximum_sites=3 * JUNCTION_BUDGET.max_vertices,
        maximum_traces=2 * JUNCTION_BUDGET.max_vertices,
    )
    if path is None:
        return ()
    xyz = shapely.get_coordinates(path)
    out = [xyz[0]]
    position = 0
    while position < len(xyz) - 1:
        for candidate in range(len(xyz) - 1, position, -1):
            if centre.covers(shapely.LineString([xyz[position], xyz[candidate]])):
                break
        else:
            return ()
        out.append(xyz[candidate])
        position = candidate
    return out


def _ports(crossing):
    ends = shapely.get_coordinates(crossing.course)[[0, -1]]
    for origin, opposite in zip(ends, ends[::-1], strict=True):
        direction = (origin - opposite) / np.linalg.norm(origin - opposite)
        # Keep the first turn outside the landing and cut just inside its
        # snapped edge so the original shoulder cannot leave a steep sliver.
        yield (
            origin,
            opposite,
            origin + PASSAGE_WIDTH_M * 0.875 * direction,
            origin - CONTACT_TOLERANCE_M * direction,
        )


def _paired_link(neighbours, region, flat, available, start, opposite, approach):
    """Join existing landings directly before grading a new receiving apron."""
    ports = (
        (np.linalg.norm(origin - start), other, far, lead, end)
        for other in neighbours
        for origin, far, lead, end in _ports(other)
        if np.linalg.norm(approach - lead) < np.linalg.norm(origin - start)
        and region.covers(shapely.LineString([origin, lead]))
    )
    nearest = min(ports, key=lambda item: item[0], default=None)
    if nearest is None:
        return None
    _, other, far, lead, end = nearest
    centre = available.buffer(-_clearance_radius(LINK_WIDTH_M), quad_segs=ROUND_SEGMENTS)
    knots = _link_path(flat, available, centre, approach, lead, LINK_WIDTH_M)
    if not knots:
        return None
    course = shapely.LineString([start, *knots, end])
    footprint = course.buffer(LINK_WIDTH_M / 2, quad_segs=16, cap_style="flat")
    if not course.is_simple or not available.covers(footprint):
        return None
    traversal = shapely.LineString([opposite, *course.coords, far])
    grading_area = course.buffer(
        LINK_WIDTH_M / 2 + PASSAGE_WIDTH_M, quad_segs=16, cap_style="flat"
    ).intersection(available)
    return PavementLinkLayout(
        course, traversal, footprint, destination=other, grading_area=grading_area
    )


def _landing_seats(seats, origin, elevations):
    values = np.asarray([seat[:5] for seat in seats])
    distance, points, bearing = values[:, 0], values[:, 1:3], values[:, 3:5]
    height = elevations(origin[None])[0]
    if not np.isfinite(height):
        return ()
    locations, index = np.unique(points, axis=0, return_inverse=True)
    grade = abs(elevations(locations)[index] - height) / distance
    alignment = np.sum((points - origin) * bearing, axis=1) / distance
    order = np.lexsort((distance, -alignment, grade))
    chosen = []
    for index in order[np.isfinite(grade[order])]:
        if all(
            np.linalg.norm(points[index] - points[other]) >= PASSAGE_WIDTH_M / 2
            for other in chosen
        ):
            chosen.append(index)
            if len(chosen) == _SEAT_TRIALS:
                break
    return tuple(seats[index] for index in chosen)


def _receiving_landing(layout, direction, walk, index, support):
    """Give a steep cross-slope a level approach and room to turn."""
    tail = np.asarray(layout.traversal.coords[-1])
    goal = tail + MINIMUM_END_CROSSFALL_REACH_M * direction
    step = PASSAGE_WIDTH_M * direction
    required = shapely.LineString([goal - 3 * step, goal + 2 * step]).buffer(
        PASSAGE_WIDTH_M, cap_style="flat"
    )
    receiver = layout.receiving_area
    if not receiver.covers(required):
        return None
    normal = direction[::-1] * [-1, 1] * (LINK_WIDTH_M / 2)
    edge = shapely.LineString([goal - normal, goal + normal])
    profile = pavement_edge_profile(walk, index, edge)
    if profile is None or profile_grade(profile) <= CROSSING_CROSSFALL:
        return None
    course = shapely.LineString([*layout.course.coords[:-1], tail, goal])
    if not course.is_simple:
        return None
    floor = shapely.LineString([goal - 2 * step, goal + step]).buffer(
        PASSAGE_WIDTH_M, cap_style="flat"
    )
    # Transition across the existing pavement. Only the outside verge and
    # the incoming strip can take a retaining edge.
    strip = course.buffer(LINK_WIDTH_M / 2, quad_segs=16, cap_style="flat")
    shoulder = course.buffer(LINK_WIDTH_M / 2 + PASSAGE_WIDTH_M, quad_segs=3)
    blend = shoulder.union(floor.buffer(PASSAGE_WIDTH_M, join_style="mitre"))
    apron = blend.intersection(receiver)
    footprint = strip.intersection(support).union(apron)
    if footprint.geom_type != "Polygon" or footprint.interiors:
        return None
    rim = apron.boundary.difference(strip.buffer(LINK_SPACING_M))
    rim = rim.difference(receiver.boundary.buffer(LINK_SPACING_M))
    landing = TurningSpace(floor, rim, profile.interpolate(0.5, normalized=True).z)
    traversal = shapely.LineString([*layout.traversal.coords, goal])
    return PavementLinkLayout(course, traversal, footprint, receiver, landing)


def receiving_walk_turns(layout, surfaces):
    area = layout.receiving_area
    if area is None or area.is_empty:
        return
    rectangle = shapely.get_coordinates(area.minimum_rotated_rectangle)[:4]
    if len(rectangle) != 4:
        return
    edges = np.roll(rectangle, -1, axis=0) - rectangle
    lengths = np.linalg.norm(edges, axis=1)
    edge = lengths.argmax()
    along = edges[edge] / lengths[edge]
    tail = np.asarray(layout.traversal.coords[-1])
    clear = area.buffer(-LINK_WIDTH_M / 2)
    walk = _surface_mesh(
        [
            v[f]
            for name in PAVED_WALK_MATERIALS
            for v, f in (crop_triangles(*surfaces[name], area.bounds),)
        ]
    )
    index = surface_index(walk)
    side = _BEARINGS[:, ::-1] * [-1, 1] * (LINK_WIDTH_M / 2)
    support = layout.footprint.union(area).buffer(CONTACT_TOLERANCE_M)
    original = list(layout.course.coords)[:-1]
    tries = 0
    for direction in (along, -along):
        landing = _receiving_landing(layout, direction, walk, index, support)
        if landing is not None:
            yield landing
            tries += 1
            if tries >= _SEAT_TRIALS:
                return
        order = np.argsort(-(_BEARINGS @ direction), kind="stable")
        for reach in MINIMUM_END_CROSSFALL_REACH_M * np.array([1, 2 / 3, 1 / 3]):
            goal = tail + reach * direction
            for i in order:
                step = LINK_WIDTH_M / 2 * _BEARINGS[i]
                lead, end, seam = goal - step, goal + step, goal + 2 * step
                if not clear.covers(shapely.LineString([tail, lead, seam])):
                    continue
                edge = shapely.LineString([seam - side[i], seam + side[i]])
                profile = pavement_edge_profile(walk, index, edge)
                if profile is None or profile_grade(profile) > CROSSING_CROSSFALL:
                    continue
                course = shapely.LineString([*original, tail, lead, seam])
                if not course.is_simple:
                    continue
                replacement = course.buffer(
                    LINK_WIDTH_M / 2, quad_segs=16, cap_style="flat"
                )
                footprint = replacement.intersection(support)
                if footprint.geom_type != "Polygon":
                    continue
                traversal = shapely.LineString([*layout.traversal.coords, lead, end])
                yield PavementLinkLayout(course, traversal, footprint)
                tries += 1
                if tries >= _SEAT_TRIALS:
                    return


def _hillside_links(
    seams, opposite, approach, seats, axes, paved, available, ground, width
):
    tries = 0
    emitted = set()
    for *_, tail in seats:
        turn = turning_floor(axes, tail, paved)
        if turn is None:
            continue
        centre, floor, apron = turn
        if not available.covers(apron) or tuple(centre) in emitted:
            continue
        emitted.add(tuple(centre))
        for start in seams:
            plan = hillside_course(
                start, approach, centre, ground, available, _SEAT_TRIALS
            )
            if plan is None:
                continue
            course, level = plan
            strip = course.buffer(LINK_WIDTH_M / 2, quad_segs=16, cap_style="flat")
            if not available.covers(strip):
                continue
            area = strip.union(apron)
            if area.geom_type != "Polygon" or area.interiors:
                continue
            traversal = shapely.LineString([opposite, *course.coords])
            landing = TurningSpace(floor, apron.boundary.difference(strip), level)
            start_pad = departure_apron(
                course, shapely.get_parts(paved), available, width
            )
            if start_pad is not None:
                pad, edge = start_pad
                wider = area.union(pad, grid_size=1e-6)
                if (
                    edge.length > LINK_WIDTH_M
                    and wider.geom_type == "Polygon"
                    and not wider.interiors
                ):
                    yield PavementLinkLayout(
                        course, traversal, wider, landing=landing, departure=edge
                    )
            yield PavementLinkLayout(course, traversal, area, landing=landing)
            tries += 1
            if tries >= _SEAT_TRIALS:
                return


def pavement_link_layouts(
    crossing, surfaces, extent, occupied, *, routes=(), neighbours=(), facades=None
):
    window = crossing.span.centroid.buffer(LINK_REACH_M, quad_segs=4)
    window = window.intersection(extent)
    if window.is_empty:
        return
    cropped = {
        name: v[f]
        for name, mesh in surfaces.items()
        for v, f in (crop_triangles(*mesh, window.bounds),)
    }
    coverage = {}
    for name, xyz in cropped.items():
        panels = shapely.polygons(xyz[:, :, :2])
        coverage[name] = projected_union(panels[shapely.area(panels) > 1e-10], None)
    soil = shapely.union_all([coverage[name] for name in SOIL_MATERIALS])
    paved = shapely.union_all([coverage[name] for name in PAVED_WALK_MATERIALS])
    blocked = shapely.union_all(
        [
            occupied.intersection(window),
            *(coverage[name] for name in CARRIAGEWAY_MATERIALS),
        ]
    )
    available = soil.union(paved).difference(blocked).intersection(window)
    available = available.buffer(CONTACT_TOLERANCE_M)
    # A new through walk must clear projecting sills. Existing receiving
    # edges can be deliberately recessed into a facade for street access.
    through = available.difference(facades) if facades is not None else available
    radius = _clearance_radius(PASSAGE_WIDTH_M)
    centre = available.buffer(-radius - 0.004, quad_segs=ROUND_SEGMENTS)
    paving_areas = shapely.get_parts(paved)
    receivers = shapely.get_parts(
        paved.buffer(CONTACT_TOLERANCE_M).buffer(-radius, quad_segs=ROUND_SEGMENTS)
    )
    walk = _surface_mesh([cropped[name] for name in PAVED_WALK_MATERIALS])
    support = _surface_mesh(
        [cropped[name] for name in (*SOIL_MATERIALS, *PAVED_WALK_MATERIALS)]
    )
    flat = PavedWalkSurface(Mesh(
        np.c_[support.vertices[:, :2], np.zeros(len(support.vertices))],
        support.triangles,
    ))

    def link_layouts(
        origin, opposite, approach, start, region, target, seats, *, reshape_landing=False
    ):
        for _, x, y, dx, dy, lead, tail in seats:
            seam = (x, y)
            if reshape_landing:
                seam = tail + LINK_WIDTH_M / 2 * np.array([dx, dy])
                if not target.covers(shapely.LineString([(x, y), seam])):
                    continue
            knots = _link_path(flat, available, region, approach, lead, PASSAGE_WIDTH_M)
            if not knots:
                continue
            course = shapely.LineString([start, *knots, seam])
            outline = course.buffer(LINK_WIDTH_M / 2, quad_segs=16, cap_style="flat")
            footprint = outline.intersection(available).buffer(0)
            if (
                footprint.geom_type == "Polygon"
                and extent.covers(footprint)
                and footprint.intersection(blocked).area
                <= CONTACT_TOLERANCE_M * footprint.length
            ):
                traversal = shapely.LineString(
                    [opposite, origin, *knots, tail]
                    if reshape_landing
                    else [opposite, *course.coords, tail]
                )
                receiver = (
                    next(
                        (
                            part.intersection(available)
                            for part in paving_areas
                            if part.covers(shapely.Point(tail))
                        ),
                        None,
                    )
                    if reshape_landing
                    else None
                )
                yield PavementLinkLayout(course, traversal, footprint, receiver)

    landings = []
    elevations = None
    axes = ground = None
    for origin, opposite, approach, start in _ports(crossing):
        origin_point = shapely.Point(origin)
        opposite_point = shapely.Point(opposite)
        region = next(
            (part for part in shapely.get_parts(centre) if part.covers(origin_point)),
            None,
        )
        if region is None or not region.covers(shapely.LineString([origin, approach])):
            continue
        if neighbours:
            link = _paired_link(neighbours, region, flat, through, start, opposite, approach)
            if link is not None:
                yield link
        targets = [
            receiver.intersection(region)
            for receiver in receivers
            if receiver.distance(origin_point) > PASSAGE_WIDTH_M
            and receiver.distance(opposite_point) > PASSAGE_WIDTH_M
        ]
        targets = sorted(
            (part for part in targets if part.area >= PASSAGE_WIDTH_M**2 / 4),
            key=lambda part: (part.distance(origin_point), part.wkb),
        )
        seams = (
            landing_seams(
                origin, approach, crossing.span, walk, LINK_WIDTH_M, _SEAT_SPACING_M
            )
            if routes and targets
            else ()
        )
        for target in targets[:2]:
            seats = _receiver_seats(target, region, walk, origin)
            if not seats:
                continue
            if elevations is None:
                elevations = indexed_surface_elevations((walk.vertices, walk.triangles))
            turns = _landing_seats(seats, origin, elevations)
            if seams:
                if axes is None:
                    axes = walk_axes(routes, window)
                    ground = indexed_surface_elevations(
                        (support.vertices, support.triangles)
                    )
                yield from _hillside_links(
                    seams, opposite, approach, turns, axes, paved, available, ground,
                    crossing.width,
                )
            sampled = seats[:: max(len(seats) // _SEAT_TRIALS, 1)][:_SEAT_TRIALS]
            yield from link_layouts(origin, opposite, approach, start, region, target, sampled)
            landings.append((origin, opposite, approach, start, region, target, turns))
    for landing in landings:
        yield from link_layouts(*landing, reshape_landing=True)
