"""Fit ramp surfaces between mapped elevated and at-grade road ports."""

from dataclasses import replace
from itertools import pairwise, product

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridge_lane_layout import network_lane_paint
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.passage_pavement import triangle_weights
from outshine.architecture.transport.rail_foundations import RailFoundationIndex
from outshine.architecture.transport.road_bridge_networks import fit_bridge_surface
from outshine.architecture.transport.road_bridge_piers import _span_piers
from outshine.architecture.transport.road_bridges import (
    APPROACH_SLOPE_SAMPLE_M,
    _lower_routes,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.road_landing_profiles import fixed_join_curvature
from outshine.architecture.transport.road_surface_constraints import BRIDGE_CROSSFALL
from outshine.architecture.transport.stacked_bridge_approaches import (
    StackedBridgeApproach,
    _retaining_wall,
    shore_ground,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import PIER_RADIUS_M, carried_clearance
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import route_area

LOCAL_LANE_WIDTH_M = 3.0
EDGE_GIRDER_SLAB_DEPTH_M = 0.5
PIER_PITCH_M = 24.0
WALK_BEAM_SPAN_M = 1.5 * PIER_PITCH_M


def _uses_lower_clearance(top, lower, slab_depth):
    points = top.vertices[top.triangles]
    plan = shapely.polygons(points[:, :, :2])
    index = shapely.STRtree(plan)
    reserve = slab_depth + carried_clearance(lower.tracks)
    flat = lower.footprint
    for approach in lower.shore_approaches:
        old_surface = approach.replaced_surface
        flat = flat.difference(
            approach.footprint if old_surface is None else old_surface
        )
        deck = approach.top.vertices[approach.top.triangles]
        deck_plan = shapely.polygons(deck[:, :, :2])
        i, j = index.query(deck_plan, "intersects")
        overlap = shapely.intersection(deck_plan[i], plan[j])
        valid = shapely.area(overlap) > 1e-9
        if valid.any():
            xy, patch = shapely.get_coordinates(overlap[valid], return_index=True)
            upper_faces = points[j[valid][patch]]
            lower_faces = deck[i[valid][patch]]
            z_high = (
                triangle_weights(upper_faces[:, :, :2], xy) * upper_faces[:, :, 2]
            ).sum(axis=1)
            z_low = (
                triangle_weights(lower_faces[:, :, :2], xy) * lower_faces[:, :, 2]
            ).sum(axis=1)
            if not np.all(z_high - z_low >= reserve - 2e-6):
                return False
    hits = index.query(flat, "intersects")
    overlap = shapely.intersection(plan[hits], flat)
    valid = shapely.area(overlap) > 1e-9
    if not valid.any():
        return True
    xy, patch = shapely.get_coordinates(overlap[valid], return_index=True)
    faces = points[hits[valid][patch]]
    z = (triangle_weights(faces[:, :, :2], xy) * faces[:, :, 2]).sum(axis=1)
    return bool(np.all(z - lower.height(xy) >= reserve - 2e-6))


def _fill_pier_gaps(axis, stations, footprint, excluded, radius):
    supports = []
    for start, end in pairwise(stations):
        if end - start <= WALK_BEAM_SPAN_M:
            continue
        marks = np.r_[start, np.arange(start + 2 * radius, end - 2 * radius, 0.5), end]
        points = axis.interpolate(marks)
        feet = shapely.buffer(points, radius, quad_segs=2)
        available = np.flatnonzero(
            shapely.covers(footprint, feet) & ~shapely.intersects(excluded, feet)
        )

        gap_supports = []

        def place(foot, selected=gap_supports):
            centre = shapely.get_coordinates(foot.centroid)[0]
            selected.append((centre, foot))
            return True

        if _span_piers(
            marks, feet, available, 0, len(marks) - 1, WALK_BEAM_SPAN_M, place
        ):
            supports.extend(gap_supports)
    return tuple(supports)


def _ramp_supports(
    source,
    axis,
    footprint,
    earthworks,
    low_roads,
    lower,
    *,
    pier_radius=PIER_RADIUS_M,
    bearing_start=None,
):
    geometry = shapely.union_all(
        [
            earthworks,
            *(
                (lower.footprint, *(part.footprint for part in lower.shore_approaches))
                if lower is not None
                else ()
            ),
            *(area for _, _, area in low_roads),
            *(
                shapely.make_valid(shape)
                for name, shape, _ in source.features
                if name == "building" and footprint.intersects(shape)
            ),
        ]
    )
    stations = np.arange(16.0, axis.length - 14.0, PIER_PITCH_M)
    offsets = np.array([0.0])
    if bearing_start is not None:
        search = np.arange(0.5, PIER_PITCH_M / 4 + 0.5, 0.5)
        offsets = np.r_[offsets, np.column_stack((-search, search)).ravel()]
    candidates = (stations[:, None] + offsets).ravel()
    points = axis.interpolate(candidates)
    columns = shapely.buffer(points, pier_radius, quad_segs=2)
    accepted = shapely.covers(footprint, columns) & ~shapely.intersects(
        geometry, columns
    )
    accepted = accepted.reshape(len(stations), len(offsets))
    usable = np.flatnonzero(accepted.any(axis=1))
    chosen = len(offsets) * usable + np.argmax(accepted[usable], axis=1)
    supports = tuple(
        zip(shapely.get_coordinates(points[chosen]), columns[chosen], strict=True)
    )
    if bearing_start is None:
        return supports
    bounds = np.r_[
        bearing_start,
        candidates[chosen][candidates[chosen] > bearing_start],
        axis.length,
    ]
    return supports + _fill_pier_gaps(axis, bounds, footprint, geometry, pier_radius)


def _dry_stack_obstacles(source, lower, region, feeders):
    return shapely.union_all(
        [
            lower.pavement,
            *(path for _, path in lower.walks),
            *(part.pavement for part in lower.shore_approaches),
            *(part.earthworks for part in lower.shore_approaches),
            *(
                area
                for _, _, area in _lower_routes(
                    region, (), (), source.road_bridge_context[1]
                )
            ),
            *(
                route_area(feeder.axis, feeder.width)
                for group in feeders
                for feeder in group
            ),
            *RailFoundationIndex(source.features).query(region),
            *(
                route_area(line, carriageway_width(tags))
                for name, line, tags in source.features
                if name == "transportation"
                and tags.get("brunnel") == "bridge"
                and 0 < tags.get("layer", 0) <= lower.outline_layer
                and (tags.get("class") in GRADE_LIMITS or tags.get("class") == "path")
                and line.intersects(region)
            ),
            *(
                shapely.make_valid(shape)
                for name, shape, _ in source.features
                if name in {"building", "water"} and region.intersects(shape)
            ),
        ]
    )


def _dry_stack_supports(source, deck, lower):
    separated = shapely.union_all(
        [
            shore.replaced_surface
            for shore in lower.shore_approaches
            if shore.replaced_surface is not None
        ]
    ).intersection(deck.footprint)
    occupied = deck.pavement.intersection(separated)
    if occupied.is_empty:
        return ()
    feed = getattr(source, "road_bridge_feeders", None)
    feeders = feed(deck.outline_layer, deck.footprint) if feed else ()
    blocked = _dry_stack_obstacles(source, lower, separated, feeders)
    if deck.shore_approaches:
        blocked = blocked.union(
            shapely.union_all([part.footprint for part in deck.shore_approaches])
        )
    clearance = separated.buffer(-PIER_RADIUS_M).difference(
        blocked.buffer(PIER_RADIUS_M)
    )
    if clearance.is_empty:
        return ()
    across = deck.direction[::-1] * [-1, 1]
    stations = (shapely.get_coordinates(occupied) - deck.origin) @ deck.direction
    lateral = (shapely.get_coordinates(separated) - deck.origin) @ across
    early = np.ceil(stations.min() / PIER_PITCH_M) * PIER_PITCH_M
    centers = (
        deck.origin
        + np.arange(early, stations.max(), PIER_PITCH_M)[:, None] * deck.direction
    )
    offsets = np.arange(lateral.min(), lateral.max(), PIER_RADIUS_M)
    probes = centers[:, None, :] + offsets[:, None] * across
    available = shapely.intersects_xy(clearance, probes[:, :, 0], probes[:, :, 1])
    result = []
    for row, accepted in zip(probes, available, strict=True):
        choices = np.flatnonzero(accepted)
        if not len(choices):
            continue
        low, high = offsets[choices[[0, -1]]]
        targets = low + (high - low) * np.array([0.25, 0.75])
        slots = choices[np.argmin(abs(offsets[choices, None] - targets), axis=0)]
        if offsets[slots[1]] - offsets[slots[0]] < 4 * PIER_RADIUS_M:
            slots = [choices[np.argmin(abs(offsets[choices] - (low + high) / 2))]]
        for slot in slots:
            point = row[slot]
            column = shapely.Point(point).buffer(PIER_RADIUS_M, quad_segs=2)
            result.append((point, column))
    return tuple(result)


def _fit_ramp(
    source, upper, lower, axis, ground_tail, ramp, width, tags, grid, slab_depth
):
    strip = route_area(axis, width)
    deck_pavement = strip.intersection(upper.footprint)
    footprint = strip.difference(upper.footprint)
    seam = strip.intersection(upper.footprint.boundary)
    if (
        footprint.geom_type != "Polygon"
        or seam.geom_type != "LineString"
        or seam.length < width / 2
    ):
        return None
    a, b = np.asarray(ground_tail.coords)[-2:]
    tangent = b - a
    side = tangent[::-1] * [-1, 1] / np.linalg.norm(tangent)
    tie = shapely.LineString(b + np.outer([-width / 2, width / 2], side))
    context = source.road_bridge_context[1]
    lower_routes = tuple(
        _lower_routes(
            footprint, [shapely.Point(ground_tail.coords[0])], [ground_tail], context
        )
    )
    ground = grid(footprint)
    try:
        mesh = patch_mesh(footprint, ground.height, np.zeros(2), 3.0)
        pinned = mesh.vertices.copy()
        contact = shapely.dwithin(shapely.points(pinned[:, :2]), seam, 2e-6)
        pinned[contact, 2] = upper.height(pinned[contact, :2])
        surface = Mesh(pinned, mesh.triangles)
        grade = GRADE_LIMITS[tags["class"]]
        profiles = tuple(
            part
            for offset in np.arange(-5, 6) * (0.09 * width)
            for part in shapely.get_parts(
                axis.offset_curve(offset, join_style="mitre").intersection(footprint)
            )
            if part.geom_type == "LineString"
        )
        paved = upper.pavement.union(deck_pavement).buffer(2e-6)
        deck_join = fixed_join_curvature(
            axis, seam, ramp.points[0], width, surface, upper.height, paved.covers
        )
        street = shapely.LineString(ramp.ground.points)
        after_tie = substring(
            street, ground_tail.length, ground_tail.length + 2 * width
        )
        ground_course = shapely.LineString(
            np.vstack(
                (np.asarray(after_tie.coords)[:0:-1], np.asarray(axis.coords)[::-1])
            )
        )
        ground_join = fixed_join_curvature(
            ground_course,
            tie,
            b,
            width,
            surface,
            ground.height,
            route_area(street, width).buffer(2e-6).covers,
        )
        top = fit_bridge_surface(
            surface,
            [axis],
            np.array([grade]),
            (tie, seam),
            lower_routes,
            (),
            ground,
            source,
            slab_depth=slab_depth,
            bounded_corridors=((axis, width, grade, BRIDGE_CROSSFALL),),
            crossfall_contacts=shapely.union_all((tie, seam)),
            limit_grade_change=True,
            profile_axes=profiles,
            join_curvature=(*deck_join, *ground_join),
        )
        if top is None or not _uses_lower_clearance(top, lower, slab_depth):
            return None
        solid = close_surface(top, slab_depth)
    except (ValueError, shapely.GEOSException):
        return None
    earthworks = (
        route_area(ground_tail, width)
        .intersection(footprint)
        .difference(shapely.union_all([area for area, _, _ in lower_routes]))
    )
    return StackedBridgeApproach(
        footprint,
        footprint,
        earthworks,
        (tie, seam),
        top,
        solid,
        _retaining_wall(top, earthworks, ground, slab_depth),
        ramp.layer,
        shapely.LineString(ramp.points),
        _ramp_supports(source, axis, footprint, earthworks, lower_routes, lower),
        slab_depth=slab_depth,
        road_paint=network_lane_paint(
            ((axis, tags, width),),
            footprint,
            edge_lines=True,
            origin=shapely.Point(ramp.points[0]),
        ),
        deck_pavement=deck_pavement,
    )


def _ramp_candidates(source, deck, ramps):
    for name, road, tags in source.features:
        if (
            name != "transportation"
            or id(road) not in deck.carriageways
            or tags.get("layer", 1) != deck.outline_layer
            or tags.get("class") not in GRADE_LIMITS
            or road.geom_type != "LineString"
        ):
            continue
        coords = np.asarray(road.coords)
        for end, point in enumerate(coords[[0, -1]]):
            ramp = ramps.get((deck.outline_layer, tuple(np.round(point, 6))))
            if (
                ramp is not None
                and shapely.Point(point).distance(deck.footprint.boundary) < 1.0
            ):
                yield shapely.LineString(coords[:: -1 if end else 1]), tags, ramp


def fit_stacked_bridge_ramps(source, deck, lower, vertices, quads):
    supports = _dry_stack_supports(source, deck, lower)
    if supports:
        deck = replace(deck, supports=(*(deck.supports or ()), *supports))
    ramps = getattr(source, "road_bridge_ramps", {})
    if not ramps:
        return deck
    fitted = list(deck.shore_approaches)

    def grid(footprint):
        return shore_ground(source, footprint, vertices, quads)

    for road, tags, ramp in _ramp_candidates(source, deck, ramps):
        if ramp.ground.points.shape[0] < 2:
            continue
        start = shapely.get_coordinates(road.interpolate(6))[0]
        street = shapely.LineString(ramp.ground.points)
        reach = min(25.0, street.length - 1.5 * APPROACH_SLOPE_SAMPLE_M)
        if reach < 6:
            continue
        widest = carriageway_width(tags)
        lanes = 2 if ramp.entry and ramp.exit else 1
        widths = [widest]
        if (
            "width" not in tags
            and "lanes" not in tags
            and widest > lanes * LOCAL_LANE_WIDTH_M
        ):
            widths.append(lanes * LOCAL_LANE_WIDTH_M)
        lengths = {
            reach,
            min(reach, street.length - 5.0),
            min(reach, 18.0),
            min(reach, 8.0),
        }
        lengths = sorted((length for length in lengths if length >= 6.0), reverse=True)
        for depth, width, length in product(
            (SLAB_DEPTH, EDGE_GIRDER_SLAB_DEPTH_M), widths, lengths
        ):
            tail = substring(street, 0, length)
            axis = shapely.LineString(
                np.vstack((start, ramp.points, np.asarray(tail.coords)[1:]))
            )
            option = _fit_ramp(
                source,
                deck,
                lower,
                axis,
                tail,
                ramp,
                width,
                tags,
                grid,
                depth,
            )
            if option is not None and not any(
                option.footprint.intersection(other.footprint).area > 1e-7
                for other in fitted
            ):
                fitted.append(option)
                break
    if not fitted:
        return deck
    pavement = shapely.union_all([approach.deck_pavement for approach in fitted])
    return replace(
        deck,
        shore_approaches=tuple(fitted),
        pavement=deck.pavement.union(pavement),
        lane_space=deck.lane_space.union(pavement),
    )
