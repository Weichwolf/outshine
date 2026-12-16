"""Resolve rail deck profiles on source courses before viewport clipping."""

from functools import cached_property, partial

import shapely

from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.elevated_rail import (
    DECK_CLEARANCE_MARGIN,
    canonical_rail_deck_features,
    deck_footprint,
    deck_groups,
    lower_corridors,
    terrain_upper_bound,
)
from outshine.architecture.transport.rail_deck_alignment import (
    RailTerminal,
    deck_approach_height,
)
from outshine.architecture.transport.rail_deck_profiles import fit_rail_deck_profile
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.rail_tunnels import RAIL_APPROACH_REACH_M
from outshine.architecture.transport.route_tiles import geography
from outshine.terrain.ground_surface import at_grade_routes, terrain_triangles
from outshine.terrain.lattice import terrain_height


def rail_deck_profiles(source):
    if getattr(source, "road_terrain", None) is None:
        return None
    return _RailDeckProfiles(source)


class _RailDeckProfiles:
    def __init__(self, source):
        self.source = source
        self._profiles = {}

    @cached_property
    def groups(self):
        source = self.source
        graph = source.rail_context_graph
        if not any(
            path.attributes.domain[0] == "rail"
            and path.attributes.domain[2] == "bridge"
            for path in graph.paths
        ):
            return ()
        features = source.viaduct_context
        water = shapely.union_all(
            [area for name, area, _ in features if name == "water"]
        )
        bridges = [
            item
            for item in canonical_rail_deck_features(features, graph, source.metric)
            if item[0] == "transportation" and item[2].get("brunnel") == "bridge"
        ]
        if not bridges:
            return ()
        bounds = shapely.box(*shapely.total_bounds([shape for _, shape, _ in bridges]))
        frontiers = shapely.MultiPoint(
            [
                source.metric(*geography(edge.node.point))[0]
                for edge in graph.frontiers
                if edge.node.domain[0] == "rail" and edge.node.domain[2] == "bridge"
            ]
        )
        return tuple(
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

    def fit(self, group):
        if group not in self._profiles:
            self._profiles[group] = self._fit(group)
        return self._profiles[group]

    def _fit(self, group):
        features = self.source.viaduct_context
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
        grid = self.source.road_terrain.grid(max(map(abs, scope.bounds)))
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

    def __call__(self, mode, tracks):
        if mode != "rail":
            return None
        candidates = [
            group
            for group in self.groups
            if len(group) == len(tracks)
            and all(
                any(other.buffer(4e-6).covers(track) for other in group)
                for track in tracks
            )
        ]
        if len(candidates) != 1:
            return None
        return self.fit(candidates[0])

    def approach_grade(self, extent, height):
        """Carry approach grades from connected decks beyond the mesh window."""
        source = self.source
        nearby = [
            group
            for group in self.groups
            if all(extent.disjoint(line) for line in group)
            and any(extent.dwithin(line, RAIL_APPROACH_REACH_M) for line in group)
        ]
        if not nearby:
            return height
        lines = [
            line
            for _, line in surface_rail_courses(
                source.rail_context_graph, source.metric
            )
            if extent.dwithin(line, RAIL_APPROACH_REACH_M)
        ]
        ends = {line.coords[end] for line in lines for end in (0, -1)}
        terminals = {}
        for group in nearby:
            ports = [
                line.coords[end]
                for line in group
                for end in (0, -1)
                if line.coords[end] in ends
                and extent.dwithin(
                    shapely.Point(line.coords[end]), RAIL_APPROACH_REACH_M
                )
            ]
            if ports and (profile := self.fit(group)) is not None:
                for point in ports:
                    terminals[point] = RailTerminal(
                        float(profile.height(point)) + BALLAST_DEPTH
                    )
        return deck_approach_height(
            height, lines, terminals, terminal_height=source.covered_height
        )
