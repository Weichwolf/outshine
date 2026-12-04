"""Fit directionally mapped ramp forks between an elevated deck and ground."""

from collections import defaultdict
from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import split, substring

from outshine.terrain.ground_surface import ROAD_WIDTH, route_area

from .bridge_junctions import patch_mesh
from .bridges import ROAD_GUARD_SHOULDER_M
from .road_bridge_networks import BRIDGE_CLEARANCE_MARGIN_M, fit_bridge_surface
from .road_bridges import _lower_routes
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_tiles import geography
from .stacked_bridge_approaches import (
    StackedBridgeApproach,
    _retaining_wall,
    shore_ground,
)
from .surface import _sorted_boundary, close_surface
from .viaducts import SLAB_DEPTH, Viaduct, viaduct_columns

CONTACT_M = 3e-6
SURFACE_SPACING_M = 1.7
PAVING_HEIGHT_M = 0.035


def _fork_courses(graph, project):
    ends = defaultdict(list)
    for path in graph.paths:
        if path.attributes.kind not in GRADE_LIMITS:
            continue
        for nodes in (path.nodes, path.nodes[::-1]):
            ends[nodes[0], nodes[1].point].append((nodes, dict(path.attributes.tags)))

    for fork in graph.road_bridge_forks:
        keys = (
            (fork.structure, fork.structure_next),
            *((fork.ground, spoke) for spoke in fork.ground_spokes),
        )
        rows = [ends[key] for key in keys]
        if any(len(matches) != 1 for matches in rows):
            continue
        courses = []
        for [(nodes, tags)] in rows:
            axis = shapely.LineString(
                project(*np.array([geography(n.point) for n in nodes]).T)
            )
            courses.append((axis, tags))
        courses[0] = (courses[0][0].reverse(), courses[0][1])
        yield fork.structure.domain[1], tuple(courses)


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


def _parent_seat(stem, width, footprint, adjacent):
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
        route_area(substring(stem, 0, reach), width)
        .union(shared)
        .intersection(footprint)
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


def _fit_fork(source, deck, courses, adjacent, blocked, vertices, quads, earthworks=()):
    axes, tags = zip(*courses, strict=True)
    stem, *arms = axes
    widths = np.array([carriageway_width(row) for row in tags])
    rims = widths + 2 * ROAD_GUARD_SHOULDER_M
    junction = shapely.Point(stem.coords[-1])
    top_area = shapely.union_all(
        [route_area(axis, width) for axis, width in zip(axes, rims, strict=True)]
        + [junction.buffer(rims[0] / 2, quad_segs=8)]
    )
    if (
        top_area.geom_type != "Polygon"
        or top_area.intersection(blocked).area > CONTACT_M
    ):
        return None
    walks = shapely.union_all([area for _, area in deck.walks])
    replacement = top_area.intersection(deck.footprint)
    if (
        replacement.area <= CONTACT_M
        or replacement.intersection(walks).area > CONTACT_M
    ):
        return None
    root = _parent_seat(stem, rims[0], top_area, adjacent)
    if root is None or not deck.footprint.buffer(CONTACT_M).covers(root):
        return None
    abandoned = _isolated_deck_end(
        stem, deck.footprint, adjacent.union(walks), rims[0], root
    ).difference(top_area)
    low = _ground_routes(source, top_area, arms, rims[1:])
    anchors = tuple(
        _end_edge(axis, width) for axis, width in zip(arms, rims[1:], strict=True)
    )
    ground = shore_ground(source, top_area, vertices, quads)
    lattice = np.asarray(stem.coords[0])

    def seated(xy):
        elevation = ground.height(xy) + PAVING_HEIGHT_M
        at_root = shapely.dwithin(shapely.points(xy), root, CONTACT_M)
        elevation[at_root] = deck.height(xy[at_root])
        return elevation

    cuts = (root.boundary, *anchors, *(area.boundary for area, _, _ in low))
    try:
        floors = tuple(_fitted_lower_surfaces(low, earthworks, ground, lattice))
        prior = patch_mesh(top_area, seated, lattice, SURFACE_SPACING_M, breaks=cuts)
        top = fit_bridge_surface(
            prior,
            axes,
            np.array([GRADE_LIMITS[row["class"]] for row in tags]),
            (*anchors, root),
            low,
            (),
            ground,
            source,
            clearance_floors=floors,
            limit_grade_change=True,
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
    pavement = shapely.union_all(
        [route_area(axis, width) for axis, width in zip(axes, widths, strict=True)]
        + [junction.buffer(widths[0] / 2, quad_segs=8)]
    )
    approach = StackedBridgeApproach(
        top_area,
        pavement,
        earth,
        (*anchors, root),
        top,
        solid,
        _retaining_wall(top, earth, ground),
        supports=tuple(supports),
        relayered_axes=((deck.outline_layer, stem),),
        replaced_surface=replacement,
        guard_runs=_raised_edges(top, ground, shapely.union_all([root, *anchors])),
    )
    return replace(
        deck,
        footprint=deck.footprint.difference(abandoned),
        pavement=deck.pavement.difference(abandoned),
        supports=tuple(retained),
        shore_approaches=(approach,),
    )


def fit_viaduct_ramp_forks(source, decks, extent, blocked, vertices, quads, earthworks):
    graph = getattr(source, "road_bridge_graph", None)
    if not getattr(graph, "road_bridge_forks", ()):
        return {}
    fitted = {}
    for layer, courses in _fork_courses(graph, source.metric):
        stem = courses[0][0]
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
