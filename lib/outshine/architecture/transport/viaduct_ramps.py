"""Fit mapped road transitions between a viaduct and ground."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import split, substring

from outshine.geometry.polygons import polygonal_area
from outshine.geometry.route_sections import route_sections
from outshine.terrain.ground_surface import ROAD_WIDTH, route_area

from .bridge_approaches import mapped_bridge_fork_courses, mapped_relay_landings
from .bridge_junctions import patch_mesh
from .bridge_lane_layout import network_lane_paint
from .bridge_passages import GRADE_CHANGE_PER_M
from .bridges import ROAD_GUARD_SHOULDER_M
from .deck_clearance import SLAB_DEPTH
from .road_bridge_networks import fit_bridge_surface
from .road_bridges import APPROACH_SLOPE_SAMPLE_M, _lower_routes
from .road_grades import GRADE_LIMITS, carriageway_width
from .road_surface_constraints import BRIDGE_CLEARANCE_MARGIN_M
from .stacked_bridge_approaches import (
    StackedBridgeApproach,
    _retaining_wall,
    shore_ground,
)
from .surface import _sorted_boundary, close_surface
from .viaduct_ramp_layout import RampLayout, first_walking_crossing, walking_crossings
from .viaduct_relay_layouts import layered_ramp_groups, relay_layouts
from .viaducts import Viaduct, viaduct_columns

CONTACT_M = 3e-6
SURFACE_SPACING_M = 1.7
PAVING_HEIGHT_M = 0.035


def _end_edge(axis, width):
    start, end = np.asarray(axis.coords)[-2:]
    along = (end - start) / np.linalg.norm(end - start)
    side = along[::-1] * [1, -1]
    return shapely.LineString(end + np.outer([-width / 2, width / 2], side))


def _ground_routes(source, footprint, arms, widths):
    mouths = tuple(shapely.Point(axis.coords[0]) for axis in arms)
    ends = tuple(shapely.Point(axis.coords[-1]) for axis in arms)
    features, contacts = [], []
    for name, axis, tags in source.viaduct_context:
        if (
            name != "transportation"
            or tags.get("brunnel")
            or tags.get("layer", 0)
            or not axis.geom_type.endswith("LineString")
        ):
            continue
        kind = tags.get("class")
        if kind in ROAD_WIDTH:
            width = carriageway_width(tags)
            if not axis.dwithin(footprint, width / 2):
                continue
            features.append((axis, tags))
            if kind in GRADE_LIMITS:
                for end, arm_width in zip(ends, widths, strict=True):
                    if not axis.dwithin(end, CONTACT_M):
                        continue
                    swept = route_area(axis, width).intersection(footprint)
                    contacts.extend(
                        (end, piece)
                        for piece in shapely.get_parts(swept)
                        if piece.dwithin(end, width + arm_width)
                    )
        elif kind in {"rail", "transit"}:
            features.append((axis, tags))
    return tuple(_lower_routes(footprint, mouths, arms, features, landings=contacts))


def _parent_seat(stem, width, adjacent):
    strip = route_area(stem, width)
    shared = strip.intersection(adjacent)
    if shared.is_empty:
        return None
    station = shapely.line_locate_point(
        stem, shapely.points(shapely.get_coordinates(shared))
    )
    reach = max(width, float(station.max()))
    if reach + width >= stem.length:
        return None
    return (
        route_area(substring(stem, 0, reach), width).union(shared).intersection(strip)
    )


def _raised_edges(top, ground, openings):
    edges = top.vertices[_sorted_boundary(top.triangles)]
    xy = edges[:, :, :2]
    drop = edges[:, :, 2] - ground.height(xy.reshape(-1, 2)).reshape(-1, 2)
    separate = ~shapely.dwithin(shapely.points(xy.mean(axis=1)), openings, CONTACT_M)
    rails = shapely.linestrings(edges[(drop.min(axis=1) > SLAB_DEPTH) & separate])
    return tuple(
        shapely.get_parts(
            shapely.line_merge(shapely.MultiLineString(list(rails)), directed=True)
        )
    )


def _isolated_deck_end(stem, footprint, protected, width, root):
    carried = stem.intersection(footprint)
    if carried.geom_type != "LineString" or carried.length <= 2 * width:
        return shapely.Polygon()
    tip = max(stem.project(shapely.Point(xy)) for xy in carried.coords)
    limit = tip - width
    first = max(stem.project(shapely.Point(xy)) for xy in shapely.get_coordinates(root))
    reach = np.linalg.norm(np.ptp(np.asarray(footprint.bounds).reshape(2, 2), axis=0))
    tip_point = stem.interpolate(limit)
    for station in np.arange(first + width, limit - width, width / 2):
        a, centre, b = shapely.get_coordinates(
            shapely.line_interpolate_point(stem, [station - 1, station, station + 1])
        )
        side = (b - a)[::-1] * [1, -1] / np.linalg.norm(b - a)
        crossing = shapely.LineString(centre + np.outer([-reach, reach], side))
        sections = shapely.get_parts(crossing.intersection(footprint))
        local = [
            part
            for part in sections
            if part.geom_type == "LineString"
            and part.dwithin(shapely.Point(centre), CONTACT_M)
        ]
        if len(local) != 1 or local[0].intersects(protected):
            continue
        ends = np.asarray(local[0].coords)[[0, -1]]
        step = (ends[1] - ends[0]) / local[0].length * (2 * CONTACT_M)
        divider = shapely.LineString([ends[0] - step, ends[1] + step])
        tail = next(
            (
                part
                for part in shapely.get_parts(split(footprint, divider))
                if part.covers(tip_point)
            ),
            None,
        )
        if tail is not None and not tail.intersects(protected):
            return tail
    return shapely.Polygon()


def _fitted_lower_surfaces(lower, earthworks, ground, lattice):
    for work, material in earthworks:
        if material not in {"road", "paving", "sidewalk"}:
            continue
        for area, clearance, _ in lower:
            overlap = work.footprint.intersection(area)
            if overlap.area <= CONTACT_M:
                continue

            def height(xy, work=work):
                return work.heights(np.c_[xy, ground.height(xy)])

            floor = patch_mesh(overlap, height, lattice, SURFACE_SPACING_M)
            yield floor, overlap, clearance + BRIDGE_CLEARANCE_MARGIN_M


def _ramp_area(layout, axes, widths, padding_m=0.0):
    widths = widths + padding_m
    strips = [route_area(axis, width) for axis, width in zip(axes, widths, strict=True)]
    for widening in layout.widenings:
        narrow = widening.width_m + padding_m
        wide = widening.ground_width_m + padding_m
        course = widening.course
        station = course.length - widening.ground.length
        sections = route_sections(
            course,
            wide,
            width_profile=([0, station, course.length], [narrow, wide, wide]),
            spread_miters=True,
        )
        if sections is None:
            return None
        strips.extend((sections[-1], route_area(widening.ground, wide)))
    return shapely.union_all(
        [*strips, layout.junction.buffer(widths[0] / 2, quad_segs=8)]
    )


def _fit_ramp(
    source,
    deck,
    layout,
    adjacent,
    blocked,
    vertices,
    quads,
    earthworks,
    receiving_ground=None,
):
    axes, tags = zip(*layout.courses, strict=True)
    widths = np.array([carriageway_width(row) for row in tags])
    rims = widths + 2 * ROAD_GUARD_SHOULDER_M
    top_area = _ramp_area(layout, axes, widths, padding_m=2 * ROAD_GUARD_SHOULDER_M)
    if (
        top_area is None
        or top_area.geom_type != "Polygon"
        or top_area.intersection(blocked).area > CONTACT_M
    ):
        return None
    walks = shapely.union_all([area for _, area in deck.walks])
    replacement = polygonal_area(top_area.intersection(deck.footprint))
    if (
        replacement.area <= CONTACT_M
        or replacement.intersection(walks).area > CONTACT_M
    ):
        return None
    root = layout.root
    if not deck.footprint.buffer(CONTACT_M).covers(root) or (
        top_area.difference(root).intersection(adjacent).area > CONTACT_M
    ):
        return None
    protected = adjacent.union(walks)
    abandoned = shapely.union_all(
        [
            _isolated_deck_end(axis, deck.footprint, protected, width, root)
            for axis, width in zip(
                layout.carried, rims[: len(layout.carried)], strict=True
            )
        ]
    ).difference(top_area)
    toe = shapely.union_all(layout.toes)
    clearance_area = top_area.difference(toe) if toe.area else top_area
    low = _ground_routes(
        source, clearance_area, layout.ground, rims[-len(layout.ground) :]
    )
    openings = (*layout.toes, root)
    ground = shore_ground(source, top_area, vertices, quads)
    lattice = np.asarray(axes[0].coords[0])

    def seated(xy):
        elevation = ground.height(xy) + layout.rise_m
        points = shapely.points(xy)
        if receiving_ground is not None:
            seated_toe = shapely.dwithin(points, toe, CONTACT_M)
            elevation[seated_toe] = receiving_ground.heights(xy[seated_toe])
        at_root = shapely.dwithin(points, root, CONTACT_M)
        elevation[at_root] = deck.height(xy[at_root])
        return elevation

    cuts = (
        *(area.boundary if area.area else area for area in openings),
        *(area.boundary for area, _, _ in low),
    )
    if receiving_ground is not None:
        cuts = (*cuts, *receiving_ground.breaks_in(toe))
    try:
        floors = tuple(_fitted_lower_surfaces(low, earthworks, ground, lattice))
        prior = patch_mesh(top_area, seated, lattice, SURFACE_SPACING_M, breaks=cuts)
        top = fit_bridge_surface(
            prior,
            axes,
            np.array([GRADE_LIMITS[row["class"]] for row in tags]),
            openings,
            low,
            (),
            ground,
            source,
            clearance_floors=floors,
            limit_grade_change=True,
            profile_axes=layout.profile_axes,
        )
        if top is None:
            return None
        solid = close_surface(top, SLAB_DEPTH)
    except ValueError:
        return None

    removed = replacement.union(abandoned)
    retained, supports = [], []
    for centre, pier in viaduct_columns(deck):
        if top_area.covers(pier):
            supports.append((centre, pier))
        elif abandoned.covers(pier):
            continue
        elif removed.intersection(pier).area > CONTACT_M:
            return None
        else:
            retained.append((centre, pier))

    lower = shapely.union_all([area for area, _, _ in low])
    earth = top_area.difference(deck.footprint.union(lower))
    pavement = _ramp_area(layout, axes, widths)
    if pavement is None:
        return None
    crossing_walks = shapely.Polygon()
    if toe.area:
        contacts = shapely.union_all(
            [
                area
                for axis, width in zip(
                    layout.ground, rims[-len(layout.ground) :], strict=True
                )
                for area in walking_crossings(source, axis, width)
            ]
        )
        crossing_walks = polygonal_area(contacts.intersection(toe).difference(pavement))
    approach = StackedBridgeApproach(
        top_area,
        pavement,
        earth,
        openings,
        top,
        solid,
        _retaining_wall(top, earth, ground),
        supports=tuple(supports),
        relayered_axes=(
            *((deck.outline_layer, axis) for axis in layout.carried),
            *layout.relayered_axes,
        ),
        replaced_surface=replacement,
        walks=crossing_walks,
        guard_runs=_raised_edges(top, ground, shapely.union_all(openings)),
        road_paint=network_lane_paint(
            zip(axes, tags, widths, strict=True),
            pavement.difference(deck.pavement),
            edge_lines=True,
        ),
    )
    return replace(
        deck,
        footprint=deck.footprint.difference(abandoned),
        pavement=deck.pavement.difference(abandoned),
        supports=tuple(retained),
        shore_approaches=(*deck.shore_approaches, approach),
    )


def _fit_fork(source, deck, courses, adjacent, blocked, vertices, quads, earthworks=()):
    (stem, tags), *arms = courses
    width = carriageway_width(tags) + 2 * ROAD_GUARD_SHOULDER_M
    root = _parent_seat(stem, width, adjacent)
    if root is None:
        return None
    layout = RampLayout(
        courses,
        tuple(axis for axis, _ in arms),
        (stem,),
        root,
        tuple(
            _end_edge(axis, carriageway_width(row) + 2 * ROAD_GUARD_SHOULDER_M)
            for axis, row in arms
        ),
        shapely.Point(stem.coords[-1]),
        PAVING_HEIGHT_M,
    )
    return _fit_ramp(
        source, deck, layout, adjacent, blocked, vertices, quads, earthworks
    )


def _fit_viaduct_ramp_forks(
    source, decks, extent, blocked, vertices, quads, earthworks
):
    graph = getattr(source, "road_bridge_graph", None)
    if not getattr(graph, "road_bridge_forks", ()):
        return {}
    fitted = {}
    for fork, courses in mapped_bridge_fork_courses(graph, source.metric):
        at_mouth, tags = courses[0]
        stem = at_mouth.reverse()
        courses = ((stem, tags), *courses[1:])
        layer = fork.structure.domain[1]
        if not extent.intersects(stem):
            continue
        parents = [
            deck
            for deck in decks
            if isinstance(deck, Viaduct)
            and deck.outline_layer == layer
            and deck.stack_spacing is None
            and deck.deck_grade is None
            and not (deck.tracks or deck.shore_approaches or deck.steel_truss)
            and deck.pavement.buffer(CONTACT_M).covers(shapely.Point(stem.coords[0]))
            and stem.intersection(deck.footprint).length > 0.85 * stem.length
        ]
        if len(parents) != 1:
            continue
        (deck,) = parents
        if id(deck) in fitted:
            continue
        adjacent = shapely.union_all(
            [
                route_area(axis, carriageway_width(tags))
                for _, axis, tags in source.features
                if id(axis) in deck.carriageways
                and axis.intersection(stem).length <= CONTACT_M
            ]
        )
        obstacles = shapely.union_all(
            [*blocked, *(item.footprint for item in decks if item is not deck)]
        )
        ramp = _fit_fork(
            source, deck, courses, adjacent, obstacles, vertices, quads, earthworks
        )
        if ramp is not None:
            fitted[id(deck)] = ramp
    return fitted


def _crossing_ramp_layouts(source, deck, carried, tags, ground):
    width = carriageway_width(tags)
    if ground.road.width != width:
        return
    rim = width + 2 * ROAD_GUARD_SHOULDER_M
    axis = ground.road.axis
    contact = first_walking_crossing(source, axis, rim)
    band = APPROACH_SLOPE_SAMPLE_M
    if contact is None or contact <= 2 * band:
        return
    tail = substring(axis, 0, contact - band)
    if not shapely.Point(carried.coords[0]).dwithin(
        shapely.Point(tail.coords[0]), CONTACT_M
    ):
        return
    rise = (
        deck.height(np.asarray(tail.coords[:1]))[0]
        - source.height(np.asarray(tail.coords[-1:]))[0]
    )
    if not np.isfinite(rise) or rise <= 0:
        return
    grade = GRADE_LIMITS[tags["class"]]
    transition = grade / GRADE_CHANGE_PER_M
    start = max(2 * band, rise / grade + transition / 2 - tail.length)
    stop = min(carried.length, start + 2 * transition)
    toe = route_area(substring(tail, tail.length - band, tail.length), rim)
    for head in np.unique(np.r_[np.arange(start, stop, rim), stop]):
        head = float(head)
        if head < 2 * band:
            continue
        lead = substring(carried, head, 0)
        course = shapely.remove_repeated_points(
            shapely.LineString([*lead.coords, *tail.coords]), tolerance=CONTACT_M
        )
        if not course.is_simple:
            continue
        root = route_area(substring(course, 0, band), rim)
        yield RampLayout(
            ((course, tags),), (tail,), (lead,), root, (toe,), shapely.Point(), 0.0
        )


def _fit_crossing_ramps(
    source, deck, extent, blocked, motors, vertices, quads, earthworks, ground_sections
):
    rows = [
        (axis, tags)
        for _, axis, tags in source.features
        if id(axis) in deck.carriageways
        and tags.get("ramp") in (1, "1", "yes")
        and tags.get("class") in GRADE_LIMITS
        and axis.geom_type == "LineString"
    ]
    for axis, tags in rows:
        adjacent = shapely.union_all(
            [
                route_area(other, carriageway_width(row))
                for _, other, row in source.features
                if id(other) in deck.carriageways and other is not axis
            ]
        )
        for carried in (axis, axis.reverse()):
            key = deck.outline_layer, tuple(np.round(carried.coords[0], 6))
            ground = motors.get(key)
            if ground is None or ground.road is None:
                continue
            if any(
                carried.intersection(approach.footprint).length >= carried.length / 2
                for approach in deck.shore_approaches
            ):
                continue
            obstacles = blocked.union(
                shapely.union_all([a.footprint for a in deck.shore_approaches])
            )
            for layout in _crossing_ramp_layouts(source, deck, carried, tags, ground):
                if not layout.courses[0][0].intersects(extent):
                    continue
                fitted = _fit_ramp(
                    source,
                    deck,
                    layout,
                    adjacent,
                    obstacles,
                    vertices,
                    quads,
                    earthworks,
                    receiving_ground=ground_sections()
                    if ground_sections is not None
                    else None,
                )
                if fitted is not None:
                    deck = fitted
                    break
    return deck


def _fit_layered_ramps(
    source,
    deck,
    graph,
    extent,
    blocked,
    vertices,
    quads,
    earthworks,
    ground_sections,
    relay_landings,
):
    for group in layered_ramp_groups(source, deck, graph, relay_landings):
        trunk = group[0]
        carried = trunk.bridge.intersection(deck.pavement).length
        if (
            carried
            < min(trunk.bridge.length, 2 * carriageway_width(trunk.tags)) - CONTACT_M
        ):
            continue
        hosts = tuple(row.bridge.buffer(CONTACT_M) for row in group)
        adjacent = shapely.union_all(
            [
                route_area(axis, carriageway_width(tags))
                for _, axis, tags in source.features
                if id(axis) in deck.carriageways
                and not any(
                    axis.intersection(host).length
                    >= 0.5 * min(axis.length, row.bridge.length)
                    for host, row in zip(hosts, group, strict=True)
                )
            ]
        )
        obstacles = blocked.union(
            shapely.union_all([a.footprint for a in deck.shore_approaches])
        )
        for layout in relay_layouts(source, deck, group):
            if not any(axis.intersects(extent) for axis, _ in layout.courses):
                continue
            fitted = _fit_ramp(
                source,
                deck,
                layout,
                adjacent,
                obstacles,
                vertices,
                quads,
                earthworks,
                receiving_ground=ground_sections()
                if ground_sections is not None
                else None,
            )
            if fitted is not None:
                deck = fitted
                break
    return deck


def fit_viaduct_ramps(
    source, decks, extent, blocked, vertices, quads, earthworks, ground_sections=None
):
    fitted = _fit_viaduct_ramp_forks(
        source, decks, extent, blocked, vertices, quads, earthworks
    )
    motors, _ = getattr(source, "road_bridge_context", ({}, ()))
    graph = getattr(source, "road_bridge_graph", None)
    layered = getattr(graph, "road_bridge_relays", ())
    if not (motors or layered):
        return fitted
    relay_landings = (
        mapped_relay_landings(graph, source.metric)
        if any(relay.ground_next is not None for relay in layered)
        else {}
    )
    for original in decks:
        deck = fitted.get(id(original), original)
        if (
            not isinstance(deck, Viaduct)
            or not deck.carriageways
            or (
                deck.stack_spacing is not None
                or deck.deck_grade is not None
                or deck.steel_truss
                or deck.tracks
            )
        ):
            continue
        obstacles = shapely.union_all(
            [*blocked, *(other.footprint for other in decks if other is not original)]
        )
        revised = _fit_crossing_ramps(
            source,
            deck,
            extent,
            obstacles,
            motors,
            vertices,
            quads,
            earthworks,
            ground_sections,
        )
        if layered:
            revised = _fit_layered_ramps(
                source,
                revised,
                graph,
                extent,
                obstacles,
                vertices,
                quads,
                earthworks,
                ground_sections,
                relay_landings,
            )
        if revised is not original:
            fitted[id(original)] = revised
    return fitted
