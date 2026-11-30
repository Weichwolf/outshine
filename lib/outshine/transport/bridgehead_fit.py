"""Fit and publish source-directed road approaches to a water bridge."""

from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.terrain.ground_surface import route_area

from .balanced_cantilever import deck_band
from .bridge_junctions import BridgeJunction, patch_mesh
from .bridgehead_roads import lower_bridgehead_roads, mapped_bridgehead_roads
from .bridgehead_walks import BridgeheadWalk, draw_bridgehead_walk, fit_bridgehead_walks
from .cantilever_anchors import CantileverBank, fit_cantilever_bank
from .road_bridge_piers import RoadBridgePier, fit_road_bridge_piers
from .road_cut import RoadCut, _soil_patch, fit_road_cut
from .road_grades import GRADE_LIMITS, SHOULDER_GRADE, carriageway_width
from .route_tiles import geography
from .stacked_bridge_approaches import _anchor_cuts, shore_ground
from .stacked_road_profiles import RoadOpening, RoadSurface, fit_stacked_road_profiles
from .surface import _orient_surface, _sorted_boundary, close_surface
from .viaducts import SLAB_DEPTH


@dataclass(frozen=True, slots=True)
class RoadBridgehead:
    surfaces: tuple[Mesh, ...]
    roads: tuple[RoadSurface, ...]
    openings: tuple[RoadOpening, ...]
    cut: RoadCut
    piers: tuple[RoadBridgePier, ...]
    lower_sources: frozenset
    upper_pavement: shapely.Geometry
    walks: tuple[BridgeheadWalk, ...] = ()
    cantilever_bank: CantileverBank | None = None

    @property
    def terrain(self):
        return BridgeJunction(
            self.cut.footprint, _join_meshes((self.cut.soil, *self.surfaces[1:]))
        )

    @property
    def lower_pavement(self):
        return shapely.union_all(
            [
                shapely.union_all(shapely.polygons(mesh.vertices[mesh.triangles, :2]))
                for mesh in self.surfaces[1:]
            ]
        )


def _join_meshes(parts):
    offsets = np.r_[0, np.cumsum([len(p.vertices) for p in parts])]
    return Mesh(
        np.concatenate([p.vertices for p in parts]),
        np.concatenate(
            [
                p.triangles + offset
                for p, offset in zip(parts, offsets[:-1], strict=True)
            ]
        ),
    )


def _anchor(axis, width):
    points = shapely.get_coordinates(axis)
    direction = points[1] - points[0]
    normal = direction[::-1] * [1, -1] / np.linalg.norm(direction)
    return shapely.LineString(points[0] + np.outer([-width / 2, width / 2], normal))


def _pavement(area, anchors, ground, recipe):
    return patch_mesh(
        area,
        ground.height,
        np.zeros(2),
        recipe.mesh_spacing_m,
        breaks=_anchor_cuts(anchors, area),
    )


def _upper_footprint(head):
    return shapely.union_all(
        [
            route_area(road.axis, road.width)
            for road in (head.exit, head.entry, head.trunk)
        ],
        grid_size=1e-6,
    )


def _upper_road(ground, recipe, head, span, area):
    roads = head.exit, head.entry, head.trunk
    axes = tuple(road.axis for road in roads)
    widths = tuple(road.width for road in roads)
    from_ties = (*axes[:-1], axes[-1].reverse())
    anchors = tuple(
        _anchor(axis, width) for axis, width in zip(from_ties, widths, strict=True)
    )
    surface = _pavement(area, anchors, ground, recipe)
    vertices = surface.vertices.copy()
    seat = shapely.dwithin(shapely.points(vertices[:, :2]), anchors[-1], 2e-6)
    vertices[seat, 2] = span.height(vertices[seat, :2])
    return RoadSurface(
        Mesh(vertices, surface.triangles),
        axes,
        anchors,
        np.array([road.grade for road in roads]),
        recipe.ground_relief_m,
    )


def _lower_alignment(road, upper_area, reach):
    axis, width = road.axis, road.width
    crossing = route_area(axis, width).intersection(upper_area)
    points = shapely.points(shapely.get_coordinates(axis.intersection(upper_area)))
    stations = shapely.line_locate_point(axis, points)
    axis = substring(
        axis, max(0, stations.min() - reach), min(axis.length, stations.max() + reach)
    )
    return replace(road, axis=axis), crossing


def _lower_road(road, area, ground, recipe):
    axis, width = road.axis, road.width
    anchors = (_anchor(axis, width), _anchor(axis.reverse(), width))
    surface = _pavement(area, anchors, ground, recipe)
    return RoadSurface(
        surface,
        (axis,),
        anchors,
        np.array([road.grade]),
        recipe.ground_relief_m,
    )


def _cut_reservations(source, replaced, ground_leads, extent):
    tolerance = 2e-6
    leads = [
        (
            lead.axis.buffer(tolerance, cap_style="flat"),
            shapely.Point(lead.axis.coords[-1]),
            lead.axis.buffer(lead.width),
            min(lead.width, lead.axis.length) / 2,
        )
        for lead in ground_leads
    ]
    for path in source.road_bridge_graph.paths:
        kind = path.attributes.kind
        if (
            path.source in replaced
            or path.attributes.domain[1] != 0
            or kind not in GRADE_LIMITS
        ):
            continue
        xy = source.metric(
            *np.asarray([geography(node.point) for node in path.nodes]).T
        )
        tags = dict(path.attributes.tags) | {"class": kind}
        axis = shapely.LineString(xy)
        protected = route_area(axis, carriageway_width(tags))
        for matched, junction, shoulder, minimum in leads:
            if (
                axis.dwithin(junction, tolerance)
                or axis.intersection(matched).length > minimum
            ):
                protected = protected.difference(shoulder)
        yield protected
    if buildings := getattr(source, "buildings_in", None):
        yield from buildings(extent)
    else:
        yield from (shape for layer, shape, _ in source.features if layer == "building")


def _deck_bearing(deck, edge, crossing):
    tolerance = 2e-6
    if edge.difference(crossing.pavement).length > tolerance:
        raise ValueError("ramp bearing is outside the receiving pavement")
    boundary = _sorted_boundary(_orient_surface(deck.vertices, deck.triangles))
    blocks = deck.vertices[boundary]
    near = shapely.dwithin(shapely.points(blocks[..., :2]), edge, tolerance).all(axis=1)
    receiving = shapely.union_all(shapely.linestrings(blocks[near, :, :2]))
    if edge.difference(receiving.buffer(tolerance)).length > tolerance:
        raise ValueError("ramp mesh does not cover the deck bearing")
    points = np.concatenate((blocks[near].reshape(-1, 3), blocks[near].mean(axis=1)))
    if np.max(abs(crossing.span.height(points[:, :2]) - points[:, 2])) > tolerance:
        raise ValueError("ramp and deck bearing have different heights")
    return edge


def fit_bridgehead(source, vertices, quads, crossing, station, inward):
    recipe = crossing.road_access
    span, design = crossing.span, crossing.cantilever
    graph, project = source.road_bridge_graph, source.metric
    heads = mapped_bridgehead_roads(
        graph,
        project,
        source.road_bridge_context[0],
        span,
        crossing.layer,
        station,
        inward,
        design.carriageway_m,
    )
    if len(heads) != 1:
        raise ValueError("one unambiguous road bridgehead is required")
    head = heads[0]
    crossing_roads = tuple(lower_bridgehead_roads(graph, project, head))
    if not crossing_roads:
        raise ValueError("no mapped lower crossing to fit")
    lower_sources = frozenset(key for key, _ in crossing_roads)
    area = _upper_footprint(head)
    alignments, openings = zip(
        *(
            _lower_alignment(road, area, recipe.lower_approach_reach_m)
            for _, road in crossing_roads
        ),
        strict=True,
    )
    lower_areas = tuple(route_area(road.axis, road.width) for road in alignments)
    reach = recipe.shoulder_reach_m + recipe.mesh_spacing_m
    support = shapely.union_all([area, *lower_areas]).envelope.buffer(
        reach, join_style="mitre"
    )
    ground = shore_ground(source, support, vertices, quads)
    if not ground.extent.covers(support):
        raise ValueError("bridgehead terrain context lacks source coverage")
    upper = _upper_road(ground, recipe, head, span, area)
    lower = tuple(
        _lower_road(road, area, ground, recipe)
        for road, area in zip(alignments, lower_areas, strict=True)
    )
    gap = recipe.road_clearance_m + recipe.clearance_reserve_m + SLAB_DEPTH
    contacts = tuple(RoadOpening(0, j, area, gap) for j, area in enumerate(openings, 1))
    # Keep the original ground under the upper road where the network permits it.
    roads = (replace(upper, ground_relief_m=0.0), *lower)
    result = fit_stacked_road_profiles(roads, contacts, ground, source)
    if result is None:
        roads = (upper, *lower)
        result = fit_stacked_road_profiles(roads, contacts, ground, source)
    if result is None:
        raise ValueError("no feasible bridgehead pavement fit")
    protected = shapely.union_all(
        list(_cut_reservations(source, lower_sources, head.ground_leads, support))
    )
    surfaces = result
    upper, *lower = surfaces
    ties = shapely.union_all(roads[0].anchors[:-1])
    at_ground_tie = shapely.dwithin(shapely.points(upper.vertices[:, :2]), ties, 2e-6)
    ceiling = upper.vertices.copy()
    ceiling[~at_ground_tie, 2] -= 0.01
    cut = fit_road_cut(
        ground,
        lower,
        reach_m=recipe.shoulder_reach_m,
        max_grade=SHOULDER_GRADE,
        protected=protected,
        overhead=Mesh(ceiling, upper.triangles),
    )
    if cut is None:
        raise ValueError("no feasible shared road cut")
    deck = shapely.union_all(shapely.polygons(upper.vertices[upper.triangles, :2]))
    area = shapely.union_all([deck, cut.footprint]).envelope.buffer(
        recipe.mesh_spacing_m
    )
    outside = _soil_patch(ground, area.difference(cut.footprint), shapely.Polygon())
    if outside is None:
        raise ValueError("no continuous original ground around the cut")
    parts = (cut.soil, *lower, outside)
    support_ground = _join_meshes(parts)
    traffic = shapely.union_all(
        [
            protected,
            *(
                shapely.union_all(shapely.polygons(p.vertices[p.triangles, :2]))
                for p in lower
            ),
        ]
    ).buffer(recipe.pier_lateral_reserve_m)
    *arms, trunk = roads[0].axes
    axes = tuple(
        shapely.LineString(np.vstack((arm.coords, np.asarray(trunk.coords)[1:])))
        for arm in arms
    )
    seat = _deck_bearing(upper, roads[0].anchors[-1], crossing)
    piers = fit_road_bridge_piers(
        upper,
        axes,
        support_ground,
        traffic,
        slab_depth_m=SLAB_DEPTH,
        bearings=seat,
        radius_m=recipe.pier_radius_m,
        span_m=recipe.pier_span_m,
        footing_depth_m=recipe.footing_depth_m,
        minimum_exposed_m=recipe.minimum_exposed_m,
    )
    if piers is None:
        raise ValueError("no clear supports between the road ties and bridge bearing")
    result = RoadBridgehead(surfaces, roads, contacts, cut, piers, lower_sources, deck)
    try:
        bank = fit_cantilever_bank(crossing, result, ground, protected, inward)
    except (ValueError, shapely.GEOSException):
        bank = None
    result = replace(result, cantilever_bank=bank)
    return replace(
        result,
        walks=fit_bridgehead_walks(crossing, result, ground, support_ground, protected),
    )


def _deck_seat_station(crossing):
    return (
        crossing.span.length - crossing.cantilever.main_span_m
    ) / 2 + crossing.road_access.deck_seat_inset_m


def plan_water_bridgeheads(source, vertices, quads, crossing):
    if (
        crossing.road_access is None
        or crossing.cantilever is None
        or not hasattr(source, "road_bridge_graph")
    ):
        return ()
    span = crossing.span
    inner = _deck_seat_station(crossing)
    if not 0 < 2 * inner < span.length:
        return ()
    try:
        return (
            fit_bridgehead(source, vertices, quads, crossing, inner, 1),
            fit_bridgehead(source, vertices, quads, crossing, span.length - inner, -1),
        )
    except (ValueError, shapely.GEOSException):
        return ()


def bridgehead_deck_limit(crossing):
    span = crossing.span
    inner = _deck_seat_station(crossing)
    lateral = span.direction[::-1] * [-1, 1]
    points = (shapely.get_coordinates(crossing.footprint) - span.origin) @ lateral
    return deck_band(
        span, inner, span.length - inner, points.min() - 1, points.max() + 1
    )


def draw_bridgehead(meshes, approach, extent):
    if not any(
        extent.intersects(footprint)
        for footprint in (
            approach.upper_pavement,
            approach.cut.footprint,
            *(
                part.footprint
                for walk in approach.walks
                for part in (*walk.stairs, *walk.platforms)
            ),
        )
    ):
        return

    def add(material, vertices, faces):
        points, triangles = crop_triangles(vertices, np.asarray(faces), extent.bounds)
        if len(triangles):
            meshes.add(material, points, triangles)

    top = approach.surfaces[0]
    solid = close_surface(top, SLAB_DEPTH)
    rows = len(top.triangles)
    add("road", solid.vertices, solid.triangles[:rows])
    add("bridge deck", solid.vertices, solid.triangles[rows:])
    for pavement in approach.surfaces[1:]:
        add("road", pavement.vertices, pavement.triangles)
    cropped = SimpleNamespace(add=add)
    for walk in approach.walks:
        draw_bridgehead_walk(cropped, walk)
    for pier in approach.piers:
        for body in (pier.contact.body, pier.foundation):
            add("bridge deck", body.vertices, body.triangles)
