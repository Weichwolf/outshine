"""Resolve rail deck profiles on source courses before viewport clipping."""

from functools import cache, partial

import shapely

from outshine.architecture.transport.elevated_rail import (
    DECK_CLEARANCE_MARGIN,
    SLAB_DEPTH,
    canonical_rail_deck_features,
    deck_footprint,
    deck_groups,
    lower_corridors,
    terrain_upper_bound,
)
from outshine.architecture.transport.rail_deck_profiles import fit_rail_deck_profile
from outshine.architecture.transport.route_tiles import geography
from outshine.terrain.ground_surface import at_grade_routes, terrain_triangles
from outshine.terrain.lattice import terrain_height


def rail_deck_profiles(source):
    terrain = getattr(source, "road_terrain", None)
    if terrain is None:
        return None

    @cache
    def context():
        features = source.viaduct_context
        water = shapely.union_all(
            [area for name, area, _ in features if name == "water"]
        )
        graph = source.rail_context_graph
        bridges = [
            item
            for item in canonical_rail_deck_features(features, graph, source.metric)
            if item[0] == "transportation" and item[2].get("brunnel") == "bridge"
        ]
        if not bridges:
            return features, ()
        bounds = shapely.box(*shapely.total_bounds([shape for _, shape, _ in bridges]))
        frontiers = shapely.MultiPoint(
            [
                source.metric(*geography(edge.node.point))[0]
                for edge in graph.frontiers
                if edge.node.domain[0] == "rail" and edge.node.domain[2] == "bridge"
            ]
        )
        groups = tuple(
            group
            for _, mode, group, _, _ in deck_groups(
                bridges, bounds, water, allow_wet=False
            )
            if mode == "rail"
            and not any(
                frontiers.dwithin(shapely.Point(point), 4e-6)
                for line in group
                for point in (line.coords[0], line.coords[-1])
            )
        )
        return features, groups

    @cache
    def fit(group):
        features, _ = context()
        footprint = deck_footprint(group)
        if footprint.is_empty:
            return None
        scope = shapely.box(*footprint.bounds)
        features = tuple(item for item in features if item[1].intersects(scope))
        if any(
            name == "water" and shape.intersects(footprint)
            for name, shape, _ in features
        ):
            return None
        grid = terrain.grid(max(map(abs, scope.bounds)))
        if grid is None:
            return None
        vertices, quads = grid
        cells = shapely.STRtree(
            shapely.polygons(vertices[terrain_triangles(quads), :2])
        )
        height = partial(terrain_height, vertices)
        roads = at_grade_routes(
            [
                (shape, tags)
                for name, shape, tags in features
                if name == "transportation"
            ],
            scope,
        )
        ports = {
            ("rail", point)
            for line in group
            for point in (line.coords[0], line.coords[-1])
        }
        depth = SLAB_DEPTH + DECK_CLEARANCE_MARGIN
        contacts = [(footprint, depth)]
        for corridor in lower_corridors(features, scope, roads):
            if ports.intersection(corridor.endpoints):
                continue
            area = footprint.intersection(corridor.area)
            if area.area > 1e-8:
                contacts.append((area, corridor.clearance + depth))
        if len(contacts) == 1:
            return None
        return fit_rail_deck_profile(
            group,
            footprint,
            contacts,
            lambda area: terrain_upper_bound(area, cells, height),
        )

    def resolve(mode, tracks):
        if mode != "rail":
            return None
        _, groups = context()
        candidates = [
            group
            for group in groups
            if len(group) == len(tracks)
            and all(
                any(other.buffer(4e-6).covers(track) for other in group)
                for track in tracks
            )
        ]
        if len(candidates) != 1:
            return None
        return fit(candidates[0])

    return resolve
