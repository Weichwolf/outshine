import unittest
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.access_selection import select_transport_access
from outshine.architecture.transport.bridge_approaches import (
    mapped_approaches,
    mapped_bridge_feeders,
    mapped_bridge_ramps,
)
from outshine.architecture.transport.bridgehead_roads import (
    lower_bridgehead_roads,
    mapped_bridgehead_roads,
)
from outshine.architecture.transport.busway_bypasses import select_busway_bypasses
from outshine.architecture.transport.driveway_bypasses import select_driveway_bypasses
from outshine.architecture.transport.layered_path_routes import layered_path_routes
from outshine.architecture.transport.rail_cutting_sites import rail_cutting_sites
from outshine.architecture.transport.rail_design import (
    index_rail_designs,
    rail_designs_by_way,
)
from outshine.architecture.transport.rail_routes import (
    surface_rail_chains,
    surface_rail_courses,
    surface_rail_lines,
    tunnel_rail_courses,
)
from outshine.architecture.transport.rail_tunnel_context import extend_tunnel_graph
from outshine.architecture.transport.road_bridge_components import (
    canonical_width_roads,
    joined_bridge_axes,
)
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import (
    WORLD_CELLS,
    RouteTile,
    geography,
    ordered_fragments,
)
from outshine.architecture.transport.source_attributes import (
    enrich_transportation,
    transport_attributes_by_id,
)
from outshine.architecture.transport.transport_levels import transport_level_overlaps
from outshine.architecture.transport.viaduct_tracks import canonical_viaduct_tracks
from outshine.architecture.transport.water_span import WaterSpan
from outshine.geometry.geodesy import local_metric, metres_at
from outshine.sources.tiles import tile_geography
from outshine.world.road_terrain import RoadTerrain
from outshine.world.sources import LocalScene

WEST = (14, 8942, 5683)
EAST = (14, 8943, 5683)
ROAD = {"class": "secondary"}
RAIL = {"class": "rail", "subclass": "rail"}


def way(identifier, points, tags):
    return {
        "id": identifier,
        "properties": tags,
        "geometry": {"type": "LineString", "coordinates": points},
    }


def layer(*features, extent=16):
    return {"extent": extent, "features": list(features)}


class RouteGraphTest(unittest.TestCase):
    def test_bridge_context_reuses_local_clips_and_adds_remote_routes(self):
        data = layer(
            way(1, [(2, 4), (6, 4)], ROAD),
            way(2, [(14, 10), (20, 10)], RAIL),
        )
        scene = LocalScene.__new__(LocalScene)
        scene.road_terrain = RoadTerrain(scene, {WEST: {"transportation": data}})
        stride = WORLD_CELLS >> WEST[0]
        x, y = WEST[1] * stride, WEST[2] * stride
        bounds = x, y, x + stride // 2, y + stride // 2
        local = scene.road_terrain.route_graph([WEST], bounds=bounds)
        self.assertEqual(len(local.paths), 1)
        tile = scene.road_terrain.route_tiles[WEST]
        with patch.object(tile, "decode", wraps=tile.decode) as decode:
            context = scene.road_bridge_graph
            decode.assert_called_once()
        self.assertEqual(context, route_graph({WEST: data}))
        self.assertEqual(len(context.paths), 2)
        self.assertIs(context.paths[0], local.paths[0])

    def test_exterior_runs_keep_both_cuts_and_an_outside_to_outside_crossing(self):
        points = [(3, 3), (-2, 3), (-3, 18), (20, 18), (20, 8), (-2, 8), (3, 12)]
        data = layer(way(1, points, ROAD))
        with patch(
            "outshine.architecture.transport.route_tiles.intersection", wraps=shapely.intersection,
        ) as clip:
            pieces = ordered_fragments({WEST: data})
        self.assertEqual(clip.call_count, 3)
        self.assertEqual(len(pieces), 3)
        self.assertEqual(sum(not v.observed for part in pieces for v in part.vertices), 4)

    def test_overlapping_windows_share_clips_but_rebuild_seam_topology(self):
        west, east = (2, 3, 1), (2, 0, 1)
        stride = WORLD_CELLS >> 2
        step = stride // 16
        crossing = way(5, [(10, 8), (18, 8)], RAIL)
        multi = way(7, [], ROAD)
        multi["geometry"] = {
            "type": "MultiLineString",
            "coordinates": [
                [(14, 5), (18, 5), (18, 10), (14, 10)],
                [(1, 2), (2, 2)],
                [(0, 0)],
            ],
        }
        raw = {west: layer(multi, crossing), east: layer(way(6, [(-6, 8), (2, 8)], RAIL))}
        tiles = {key: RouteTile(key, data) for key, data in raw.items()}
        bounds = WORLD_CELLS - step, stride + 5 * step, step, stride + 8 * step
        first = ordered_fragments(tiles, bounds)
        self.assertEqual(first, ordered_fragments(raw, bounds))
        self.assertEqual(len(first), 4)
        self.assertEqual(len(tiles[west].fragments), 2)
        for window in (None, bounds, (3 * stride, stride, 3 * stride + step, stride + 2 * step)):
            self.assertEqual(route_graph(tiles, bounds=window), route_graph(raw, bounds=window))
        for a, b in zip(first, ordered_fragments(tiles, bounds), strict=True):
            self.assertIs(a, b)
        self.assertEqual(route_graph({west: tiles[west]}), route_graph({west: raw[west]}))

    def test_cached_cut_is_replaced_only_while_peer_is_present(self):
        west = layer(way(41, [(4032, 1075), (4119, 1000)], RAIL), extent=4096)
        east = layer(way(42, [(-31, 1045), (23, 1000)], RAIL), extent=4096)
        tile = RouteTile(WEST, west)
        alone = route_graph({WEST: tile})
        self.assertIsNotNone(alone.paths[0].nodes[-1].cut)
        joined = route_graph({WEST: tile, EAST: RouteTile(EAST, east)})
        self.assertEqual(joined, route_graph({WEST: west, EAST: east}))
        self.assertEqual(joined.seam_pairs, ((0, 1),))
        self.assertIsNot(joined.paths[0], alone.paths[0])
        again = route_graph({WEST: tile})
        self.assertIs(again.paths[0], alone.paths[0])
        self.assertEqual(again, route_graph({WEST: west}))

    def test_oblique_rail_seam_keeps_a_common_anchor_across_way_ids(self):
        west = way(41, [(4032, 1075), (4119, 1000)], RAIL)
        east = way(42, [(-31, 1045), (23, 1000)], RAIL)
        graph = route_graph(
            {WEST: layer(west, extent=4096), EAST: layer(east, extent=4096)}
        )
        self.assertEqual(graph.seam_pairs, ((0, 1),))
        self.assertEqual(graph.paths[0].nodes[-1], graph.paths[1].nodes[0])

    def test_layered_cycleway_recovers_one_ground_port_and_preserves_direction(self):
        tags = {"class": "path", "subclass": "cycleway", "foot": "yes"}
        bridge = way(
            81, [(1700, 2000), (1800, 2000)], tags | {"brunnel": "bridge", "layer": 3}
        )
        passage = way(
            82, [(1800, 2000), (1900, 2000)], tags | {"layer": -2, "oneway": 1}
        )
        ground = way(83, [(1901, 2000), (2000, 2000)], tags)
        extra = way(84, [(1900, 2001), (2000, 2001)], tags)

        def recover(*ways):
            graph = route_graph({WEST: layer(*ways, extent=4096)})
            centre = geography(graph.paths[0].nodes[0].point)
            metres = metres_at(centre[1])
            project = lambda lon, lat: local_metric(lon, lat, centre, metres)
            return list(
                layered_path_routes(graph, project, shapely.box(-300, -300, 300, 300))
            )

        for ways in ((bridge, passage, ground), (ground, bridge, passage)):
            (route,) = recover(*ways)
            self.assertEqual(route.bridge.route.source[1], 81)
            self.assertEqual(route.source.source[1], 82)
            self.assertEqual(route.ground.route.source[1], 83)
            self.assertGreater(route.ground_gap_m, 0)
            self.assertLess(route.ground_gap_m, route.width_m / 2)
            self.assertEqual(route.toward_ground, {"walk", "bicycle"})
            self.assertEqual(route.toward_bridge, {"walk"})
        self.assertEqual(recover(bridge, passage, ground, extra), [])

    def test_parallel_bus_approach_uses_the_public_street_and_keeps_boarding_access(
        self,
    ):
        one_way = ROAD | {"oneway": 1, "width": 7.0}
        busway = {"class": "busway", "access": "no", "oneway": 1}
        start, mid, end = (1950, 2000), (2005, 2021), (2070, 2000)
        branch = (
            way(11, [start, (1960, 2021), mid], busway),
            way(12, [mid, (2060, 2021), end], busway),
        )
        street = (
            way(21, [start, (2000, 2000)], one_way),
            way(22, [(2000, 2000), end], one_way),
        )
        platform = shapely.box(1980, 2013, 2040, 2018)
        stop = {
            "id": 31,
            "geometry": shapely.geometry.mapping(platform),
            "properties": {"class": "path", "subclass": "platform"},
        }
        for ordered in ((*branch, *street, stop), (stop, *street[::-1], *branch[::-1])):
            data = {"transportation": layer(*ordered, extent=4096)}
            planned, decisions = select_busway_bypasses(data, WEST)
            self.assertEqual({d.source_id for d in decisions}, {11, 12})
            self.assertTrue(all(d.replacement_ids == (21, 22) for d in decisions))
            result = {row["id"]: row for row in planned["transportation"]["features"]}
            self.assertEqual(set(result), {21, 22, 31})
            outline = shapely.geometry.shape(result[31]["geometry"])
            self.assertTrue(outline.buffer(1e-6).covers(platform))
            self.assertGreater(outline.area, platform.area)
            graph = route_graph({WEST: planned["transportation"]})
            self.assertEqual({p.source[1] for p in graph.paths}, {21, 22})
            self.assertTrue(
                all("bus" in p.attributes.public_modes for p in graph.paths)
            )
            self.assertEqual(len(set(graph.connections("bus"))), 2)

        wrong_way = way(22, [end, (2000, 2000)], one_way)
        excluded = way(22, [(2000, 2000), end], one_way | {"bus": "no"})
        extra_access = way(41, [mid, (2005, 2040)], {"class": "path"})
        rail_between = way(42, [(1980, 2012), (2040, 2012)], RAIL)
        street_between = way(43, [(2010, 2009), (2010, 2012)], ROAD)
        for rows in (
            (*branch, street[0], wrong_way, stop),
            (*branch, street[0], excluded, stop),
            (*branch, *street, stop, extra_access),
            (*branch, *street, stop, rail_between),
            (*branch, *street, stop, street_between),
        ):
            data = {"transportation": layer(*rows, extent=4096)}
            self.assertEqual(select_busway_bypasses(data, WEST), (data, ()))

    def test_driveway_bypass_keeps_the_through_street_and_other_parts(self):
        street = ROAD | {"oneway": 1}
        west = way(1, [(1950, 2000), (2015, 2000)], street)
        east = way(2, [(2015, 2000), (2090, 2000)], street)
        driveway = {"class": "service", "service": "driveway"}
        loop = [(2000, 2001), (2000, 2040), (2030, 2040), (2030, 2000)]
        access = [(2090, 2000), (2110, 2020)]
        drives = way(3, (), driveway) | {
            "geometry": {"type": "MultiLineString", "coordinates": [loop, access]}
        }
        water = layer(way(8, [(1950, 2055), (2090, 2055)], {"class": "stream"}))
        for rows in ((west, east, drives), (drives, east, west)):
            data = {"transportation": layer(*rows, extent=4096), "waterway": water}
            planned, (omission,) = select_driveway_bypasses(data, WEST)
            self.assertEqual(omission.source_id, 3)
            self.assertEqual(omission.vertices, tuple(loop))
            self.assertEqual(omission.replacement_ids, (1, 2))
            self.assertIs(planned["waterway"], water)
            retained = {row["id"]: row for row in planned["transportation"]["features"]}
            self.assertEqual(retained[3]["geometry"]["coordinates"], [access])
            self.assertEqual(retained[1], west)
            self.assertEqual(retained[2], east)
            self.assertEqual(drives["geometry"]["coordinates"], [loop, access])

        building = {
            "geometry": shapely.geometry.mapping(shapely.box(2005, 2041, 2025, 2050)),
            "properties": {},
        }
        path = way(4, [(2000, 2040), (2000, 2070)], {"class": "path"})
        junction = way(5, [(2015, 2000), (2015, 1970)], ROAD)
        reverse = way(2, [(2090, 2000), (2015, 2000)], street)
        restricted = way(2, [(2015, 2000), (2090, 2000)], street | {"bicycle": "no"})
        for rows, extra in (
            ((west, east, drives), {"building": layer(building, extent=4096)}),
            ((west, east, drives, path), {}),
            ((west, east, drives, junction), {}),
            ((west, reverse, drives), {}),
            ((west, restricted, drives), {}),
        ):
            data = extra | {"transportation": layer(*rows, extent=4096)}
            self.assertEqual(select_driveway_bypasses(data, WEST), (data, ()))

    def test_stacked_routes_keep_distinct_layers_and_optional_fragments(self):
        parking = ROAD | {
            "class": "service",
            "service": "parking_aisle",
            "brunnel": "tunnel",
            "layer": -1,
        }
        siding = {
            "id": 4,
            "properties": RAIL
            | {"service": "siding", "brunnel": "tunnel", "layer": -2},
            "geometry": {
                "type": "MultiLineString",
                "coordinates": [
                    [(1930, 1930), (2070, 2070)],
                    [(0, 1950), (100, 1850)],
                ],
            },
        }
        rows = (
            way(1, [(1900, 2000), (2100, 2000)], ROAD),
            way(
                2,
                [(2000, 1900), (2000, 2100)],
                ROAD | {"brunnel": "bridge", "layer": 1},
            ),
            way(3, [(1900, 2100), (2100, 1900)], parking),
            siding,
        )
        for ordered in (rows, rows[::-1]):
            transportation = layer(*ordered, extent=4096)
            (overlap,) = transport_level_overlaps(transportation, WEST)
            self.assertTrue(overlap.footprint.covers(shapely.Point(2000, 2000)))
            self.assertEqual(
                overlap.sources_by_level,
                ((-2, (4,)), (-1, (3,)), (0, (1,)), (1, (2,))),
            )
            graph = route_graph({WEST: transportation})
            self.assertEqual(
                sorted((p.source[1], p.attributes.domain[1]) for p in graph.paths),
                [(1, 0), (2, 1), (3, -1), (4, -2), (4, -2)],
            )

    def test_fixed_three_level_crossings_report_local_overlap(self):
        ground = way(11, [(1900, 2000), (2200, 2000)], ROAD)
        same_level = way(12, [(1950, 1980), (2000, 2030)], ROAD)
        bridge = way(
            21, [(2000, 1900), (2000, 2100)], {"class": "path", "brunnel": "bridge"}
        )
        tunnel = way(31, [(1900, 1900), (2150, 2150)], RAIL | {"brunnel": "tunnel"})
        distant_tunnel = way(
            32, [(2100, 1900), (2100, 2100)], RAIL | {"brunnel": "tunnel"}
        )
        data = {
            "transportation": layer(
                ground, same_level, bridge, tunnel, distant_tunnel, extent=4096
            )
        }
        (conflict,) = transport_level_overlaps(data["transportation"], WEST)
        self.assertEqual(
            conflict.sources_by_level, ((-1, (31,)), (0, (11,)), (1, (21,)))
        )
        self.assertTrue(conflict.footprint.contains(shapely.Point(2000, 2000)))
        self.assertEqual(
            conflict.footprint.intersection(shapely.box(2090, 1900, 2110, 2100)).area, 0
        )
        self.assertEqual(
            transport_level_overlaps(
                layer(distant_tunnel, tunnel, bridge, same_level, ground, extent=4096),
                WEST,
            ),
            (conflict,),
        )
        clipped = (2000, 1900, 2100, 2100)
        (half,) = transport_level_overlaps(data["transportation"], WEST, window=clipped)
        self.assertTrue(
            half.footprint.equals(
                conflict.footprint.intersection(shapely.box(*clipped))
            )
        )
        self.assertEqual(half.sources_by_level, conflict.sources_by_level)
        self.assertFalse(
            transport_level_overlaps(
                data["transportation"], WEST, window=(2040, 1900, 2200, 2100)
            )
        )

    def test_optional_parking_arms_are_pruned_before_preparing_the_route_graph(self):
        aisle = {"class": "service", "service": "parking_aisle"}
        routes = (
            way(1, [(2, 8), (5, 8), (9, 8), (13, 8), (14, 8)], ROAD),
            way(2, [(5, 8), (6, 5), (9, 8)], aisle),
            way(3, [(5, 8), (5, 10), (5, 12)], aisle),
            way(4, [(5, 12), (6, 13)], aisle),
            way(5, [(9, 8), (10, 11)], aisle),
            way(6, [(13, 8), (16, 10)], aisle),
            way(7, [(17, 2), (18, 2)], aisle),
            way(8, [(7, 9), (7, 11)], aisle | {"layer": 1, "brunnel": "bridge"}),
            way(9, [(13, 8), (12, 12)], aisle),
            way(10, [(12, 12), (14, 14)], {"class": "path", "subclass": "footway"}),
            way(11, [(7, 11), (7, 13)], aisle),
        )
        building = {
            "id": 45,
            "geometry": shapely.geometry.mapping(shapely.box(10, 11, 11, 12)),
            "properties": {"render_height": 5},
        }
        waterway = layer(way(31, [(0, 2), (16, 3)], {"class": "stream"}))
        for ordered in (routes, routes[::-1]):
            data = {
                "transportation": layer(*ordered),
                "building": layer(building),
                "waterway": waterway,
            }
            selected, omitted = select_transport_access(data, WEST)
            self.assertCountEqual([item.source_id for item in omitted], [3, 4])
            self.assertTrue(all(item.tile == WEST for item in omitted))
            self.assertEqual(len(data["transportation"]["features"]), len(routes))
            self.assertIs(selected["waterway"], waterway)
            graph = route_graph({WEST: selected["transportation"]})
            self.assertEqual(
                {path.source[1] for path in graph.paths}, {1, 2, 5, 6, 8, 9, 10, 11}
            )

    def test_unserved_parking_loops_yield_without_removing_distinct_ports(self):
        parking = {"class": "service", "service": "parking_aisle", "oneway": 1}
        first, second, third = (1000, 2000), (1200, 2200), (800, 2200)
        main = way(1, [(0, 2000), first, (4096, 2000)], ROAD | {"oneway": 1})
        loop = (
            way(2, [first, second], parking),
            way(3, [second, third], parking),
            way(4, [third, first], parking),
        )
        exit_road = way(5, [second, (1800, 2500)], {"class": "service"})
        destination = {
            "id": 6,
            "geometry": shapely.geometry.mapping(shapely.Point(third)),
            "properties": {"class": "parking"},
        }
        for routes, additional, accepted in (
            ((main, *loop), {}, {1}),
            ((main, *loop, exit_road), {}, {1, 2, 3, 4, 5}),
            ((main, *loop), {"poi": layer(destination, extent=4096)}, {1, 2, 3, 4}),
        ):
            for ordered in (routes, routes[::-1]):
                data = additional | {"transportation": layer(*ordered, extent=4096)}
                planned, omissions = select_transport_access(data, WEST)
                self.assertEqual(
                    {row["id"] for row in planned["transportation"]["features"]},
                    accepted,
                )
                if accepted == {1}:
                    self.assertCountEqual(
                        [row.source_id for row in omissions], [2, 3, 4]
                    )
                    physical = route_graph({WEST: planned["transportation"]})
                    source = route_graph({WEST: data["transportation"]})
                    main_nodes = frozenset(physical.paths[0].nodes)
                    self.assertEqual(
                        set(physical.connections("motor")),
                        {
                            (a, b)
                            for a, b in source.connections("motor")
                            if a in main_nodes and b in main_nodes
                        },
                    )
                else:
                    self.assertFalse(omissions)

    def test_measured_bridge_road_has_one_axis_across_a_vector_seam(self):
        tags = ROAD | {"brunnel": "bridge", "layer": 1, "oneway": 1, "width": "1"}
        graph = route_graph(
            {
                WEST: layer(way(70, [(2, 8), (8, 8), (20, 8)], tags)),
                EAST: layer(way(70, [(-4, 8), (6, 8), (12, 8)], tags)),
            }
        )
        pieces = (
            ("transportation", shapely.LineString([(0, 0), (6, 0)]), tags | {"id": 70}),
            (
                "transportation",
                shapely.LineString([(4, 1), (10, 1)]),
                tags | {"id": 70},
            ),
        )
        ((name, axis, observed),) = canonical_width_roads(
            pieces, graph, lambda x, y: np.column_stack((x, y))
        )
        self.assertEqual(name, "transportation")
        self.assertGreater(len(axis.coords), 3)
        self.assertEqual(observed["width"], "1")

    def test_joined_bridge_retains_both_banks_and_rejects_incomplete_runs(self):
        tags = ROAD | {"brunnel": "bridge", "layer": 1, "oneway": 1}
        west = layer(way(72, [(4, 12), (34, 12)], tags), extent=32)
        east = layer(way(73, [(-16, 12), (14, 12)], tags), extent=32)
        graph = route_graph({WEST: west, EAST: east})
        parts = [
            (
                "transportation",
                shapely.LineString([(0, 0), (30, 0)]),
                tags | {"id": 72},
            ),
            (
                "transportation",
                shapely.LineString([(12, 0), (42, 0)]),
                tags | {"id": 73},
            ),
        ]

        def project(x, y):
            return np.column_stack((x, y))

        ((_, axis, observed),) = joined_bridge_axes(parts, graph, project)
        self.assertEqual(axis.coords[0], geography(graph.paths[0].nodes[0].point))
        self.assertEqual(axis.coords[-1], geography(graph.paths[1].nodes[-1].point))
        self.assertEqual(len(axis.coords), 3)
        self.assertEqual(observed["seam_source_ids"], (72, 73))
        self.assertEqual(observed["oneway"], 1)
        for incomplete in (parts[:1], parts + parts[:1]):
            self.assertEqual(joined_bridge_axes(incomplete, graph, project), incomplete)
        open_east = layer(way(73, [(-16, 12), (40, 12)], tags), extent=32)
        open_graph = route_graph({WEST: west, EAST: open_east})
        self.assertEqual(joined_bridge_axes(parts, open_graph, project), parts)

    def test_surface_gauge_follows_connected_source_rail_with_unmarked_fragments(self):
        observed = way(70, [(2, 8), (7, 8)], RAIL | {"gauge": "1000"})
        separate = way(90, [(2, 9), (12, 9)], RAIL)

        def project(lon, lat):
            return 10_000 * np.column_stack((lon, lat))

        for tags, expected in ((RAIL, 1.0), (RAIL | {"gauge": "1435"}, None)):
            linked = way(80, [(7, 8), (12, 8)], tags)
            graph = route_graph({WEST: layer(observed, linked, separate)})
            resolve = index_rail_designs({}, graph, project)
            parallel, joined = sorted(
                surface_rail_lines(graph, project), key=lambda line: line.centroid.y
            )
            self.assertEqual(resolve(parallel).track.gauge_m, 1.435)
            design = resolve(joined)
            self.assertEqual(None if design is None else design.track.gauge_m, expected)

    def test_rail_bridge_fork_keeps_both_ground_spokes_for_one_carried_stem(self):
        bridge = RAIL | {"brunnel": "bridge"}
        stem = way(1, [(3, 8), (8, 8)], bridge | {"layer": 1})
        stub = way(2, [(6, 8), (8, 8)], bridge)
        main = way(3, [(8, 8), (14, 8)], RAIL)
        branch = way(4, [(8, 8), (13, 11)], RAIL)
        graph = route_graph({WEST: layer(stem, stub, main, branch)})
        (fork,) = graph.rail_bridge_forks
        self.assertEqual(fork.structure.domain[1], 1)
        self.assertEqual(len(set(fork.ground_spokes)), 2)
        contacts = list(graph.connections("rail"))
        self.assertEqual(contacts.count((fork.ground, fork.structure)), 1)
        self.assertEqual(contacts.count((fork.structure, fork.ground)), 1)
        self.assertEqual(
            {b.point for a, b in contacts if a == fork.ground and b.domain == a.domain},
            set(fork.ground_spokes),
        )
        self.assertEqual(graph.portals, ())

        other = way(5, [(3, 7), (8, 8)], bridge | {"layer": 2})
        ambiguous = route_graph({WEST: layer(stem, stub, main, branch, other)})
        self.assertEqual(ambiguous.rail_bridge_forks, ())

    def test_bridge_rail_directly_continues_into_a_tunnel_on_the_same_mode(self):
        subway = {
            "class": "transit",
            "subclass": "subway",
            "gauge": "1432",
            "oneway": 1,
        }
        bridge = way(80, [(2, 8), (7, 8)], subway | {"brunnel": "bridge", "layer": 2})
        bore = way(90, [(7, 8), (13, 8)], subway | {"brunnel": "tunnel", "layer": -1})
        road = way(100, [(7, 14), (7, 8), (7, 2)], ROAD)
        graph = route_graph({WEST: layer(bridge, bore, road)})
        (joint,) = graph.rail_tunnel_joints
        self.assertEqual(joint.bridge.point, joint.tunnel.point)
        self.assertEqual(joint.enter_modes, frozenset({"subway"}))
        self.assertFalse(joint.exit_modes)
        self.assertIn((joint.bridge, joint.tunnel), tuple(graph.connections("subway")))
        self.assertNotIn(
            (joint.tunnel, joint.bridge), tuple(graph.connections("subway"))
        )

    def test_bore_needs_one_compatible_spoke_at_the_observed_bridge_end(self):
        deck = RAIL | {"brunnel": "bridge", "layer": 1, "gauge": "1435"}
        tunnel = RAIL | {"brunnel": "tunnel", "layer": -1, "gauge": "1435"}
        bridge = way(80, [(2, 8), (7, 8)], deck)
        bore = way(90, [(7, 8), (12, 8)], tunnel)
        cases = (
            (way(90, [(7, 8), (12, 8)], tunnel | {"gauge": "1067"}),),
            (way(90, [(8, 8), (12, 8)], tunnel),),
            (way(90, [(7, 8), (7, 14)], tunnel),),
            (bore, way(100, [(7, 8), (12, 10)], tunnel)),
            (bore, way(100, [(7, 8), (13, 8)], RAIL)),
        )
        for roads in cases:
            with self.subTest(ways=roads):
                self.assertFalse(
                    route_graph({WEST: layer(bridge, *roads)}).rail_tunnel_joints
                )

    def test_mapped_private_service_lane_keeps_geometry_without_public_edges(self):
        road = way(102, [(2, 8), (9, 8)], ROAD | {"brunnel": "bridge", "layer": 2})
        other = way(112, [(2, 9), (9, 9)], ROAD)
        original = {"transportation": layer(road, other)}
        source = transport_attributes_by_id(
            (
                {
                    "vector_id": 102,
                    "osm_way": {
                        "id": 10,
                        "version": 4,
                        "tags": {
                            "lanes": "1",
                            "motor_vehicle": "private",
                            "surface": "gravel",
                        },
                    },
                },
            )
        )
        patched = enrich_transportation(original, source)["transportation"]
        graph = route_graph({WEST: patched})
        private, public = graph.paths
        self.assertEqual(dict(private.attributes.tags)["lanes"], "1")
        self.assertEqual(dict(private.attributes.tags)["surface"], "gravel")
        self.assertNotIn("motor", private.attributes.public_modes)
        self.assertIn("walk", private.attributes.public_modes)
        self.assertIn("motor", public.attributes.public_modes)
        self.assertNotIn("lanes", road["properties"])

    def test_documented_rail_gauge_fills_only_missing_rail_attributes(self):
        points = [(2, 8), (9, 8)]
        bridge = way(70, points, RAIL | {"brunnel": "bridge"})
        observed = way(80, points, RAIL | {"gauge": "1000"})
        unknown = way(90, points, RAIL)
        road = way(100, points, ROAD)
        original = {"transportation": layer(bridge, observed, unknown, road)}
        designs = rail_designs_by_way(
            [
                {
                    "ways": [70, 80, 100],
                    "gauge_mm": 1067,
                    "maximum_bore_grade": 1 / 33,
                    "references": ["Track design record"],
                }
            ]
        )

        patched = enrich_transportation(original, {}, designs)
        self.assertEqual(
            [
                feature["properties"].get("gauge")
                for feature in patched["transportation"]["features"]
            ],
            ["1067", "1000", None, None],
        )
        self.assertNotIn("gauge", bridge["properties"])

    def test_way_access_does_not_apply_to_a_group_of_unidentified_lines(self):
        axis = [(2, 8), (9, 8)]
        adjacent = [(2, 10), (9, 10)]
        grouped = way(102, axis, ROAD | {"surface": "paved"}) | {
            "geometry": {"type": "MultiLineString", "coordinates": [axis, adjacent]}
        }
        clipped = way(112, adjacent, ROAD) | {
            "geometry": {"type": "MultiLineString", "coordinates": [adjacent]}
        }
        source = transport_attributes_by_id(
            {
                "vector_id": vector_id,
                "osm_way": {
                    "id": vector_id // 10,
                    "version": 1,
                    "tags": {"motor_vehicle": "private"},
                },
            }
            for vector_id in (102, 112)
        )

        original = {"transportation": layer(grouped, clipped)}
        patched = enrich_transportation(original, source)["transportation"]
        retained, supplemented = patched["features"]

        self.assertEqual(retained, grouped)
        self.assertEqual(supplemented["properties"]["motor_vehicle"], "private")
        self.assertNotIn("motor_vehicle", clipped["properties"])

    def test_osm_way_evidence_only_supplements_its_part_of_a_merged_line(self):
        shared = [(12, 8), (2, 8)]
        other = [(2, 10), (9, 10)]
        positions = [(4, 8), (11, 8)]
        lon_lat = np.asarray(tile_geography(positions, 16, WEST))[::-1].T
        feature = way(102, shared, ROAD | {"surface": "paved"}) | {
            "geometry": {"type": "MultiLineString", "coordinates": [shared, other]}
        }
        source = transport_attributes_by_id(
            (
                {
                    "vector_id": 102,
                    "osm_way": {
                        "id": 10,
                        "version": 7,
                        "coordinates_lon_lat": lon_lat,
                        "tags": {"motor_vehicle": "private", "oneway": "yes"},
                    },
                },
            )
        )

        data = {"transportation": layer(feature)}
        parts = enrich_transportation(data, source, tile=WEST)["transportation"][
            "features"
        ]
        untouched, restricted, remainder, separate = parts
        np.testing.assert_allclose(
            restricted["geometry"]["coordinates"], positions[::-1]
        )
        self.assertEqual(restricted["properties"]["motor_vehicle"], "private")
        self.assertEqual(restricted["properties"]["oneway"], "-1")
        for part in (untouched, remainder, separate):
            self.assertEqual(part["properties"], ROAD | {"surface": "paved"})
        original = shapely.geometry.shape(feature["geometry"])
        emitted = shapely.union_all(
            [shapely.geometry.shape(part["geometry"]) for part in parts]
        )
        self.assertTrue(original.equals(emitted))

    def test_elevated_subway_course_joins_through_the_tile_edge(self):
        subway = {
            "class": "transit",
            "subclass": "subway",
            "brunnel": "bridge",
            "layer": 2,
            "gauge": "1432",
        }
        graph = route_graph(
            {
                WEST: layer(way(70, [(2, 8), (9, 8), (20, 8)], subway)),
                EAST: layer(way(70, [(-4, 8), (4, 8), (12, 8)], subway)),
            }
        )
        self.assertEqual(len(graph.seam_pairs), 1)
        courses = canonical_viaduct_tracks(graph, lambda x, y: np.column_stack((x, y)))
        (course,) = courses[2]
        self.assertEqual(course.recipe.gauge_m, 1.432)
        self.assertGreaterEqual(len(course.axis.coords), 4)
        outer = [row for path in graph.paths for row in path.nodes]
        edge_lons = [geography(node.point)[0] for node in outer]
        np.testing.assert_allclose(
            course.axis.bounds[::2], [min(edge_lons), max(edge_lons)]
        )

    def test_tunnel_context_follows_only_connected_tile_frontiers(self):
        beyond = (EAST[0], EAST[1] + 1, EAST[2])
        tunnel = RAIL | {"brunnel": "tunnel", "layer": -1}
        base = {
            WEST: layer(
                way(70, [(1, 8), (5, 8)], RAIL),
                way(71, [(5, 8), (20, 8)], tunnel),
            )
        }
        sources = {
            EAST: layer(
                way(71, [(-4, 8), (8, 8)], tunnel),
                way(72, [(8, 8), (20, 8)], tunnel),
                way(90, [(8, 2), (8, -4)], tunnel),
            ),
            beyond: layer(
                way(72, [(-4, 8), (8, 8)], tunnel),
                way(73, [(8, 8), (14, 8)], RAIL),
            ),
        }
        requested = []

        def read(key):
            requested.append(key)
            return sources[key]

        local = route_graph(base)
        result = extend_tunnel_graph(local, base, local, read, lambda _: True)
        self.assertEqual(requested, [EAST, beyond])
        self.assertEqual(len(result.portals), 2)
        self.assertEqual(len(result.seam_pairs), 2)
        self.assertEqual({frontier.source[1] for frontier in result.frontiers}, {90})

    def test_paired_tunnel_ends_change_layer_and_carry_the_course_across_tiles(self):
        outer = RAIL | {"brunnel": "tunnel", "layer": -1, "oneway": 1}
        inner = outer | {"layer": -2}
        beyond = (EAST[0], EAST[1] + 1, EAST[2])
        base = {
            WEST: layer(
                way(70, [(1, 8), (5, 8)], RAIL), way(71, [(5, 8), (20, 8)], outer)
            )
        }
        sources = {
            EAST: layer(
                way(71, [(-4, 8), (8, 8)], outer), way(72, [(8, 8), (20, 8)], inner)
            ),
            beyond: layer(
                way(72, [(-4, 8), (8, 8)], inner), way(73, [(8, 8), (14, 8)], RAIL)
            ),
        }
        local = route_graph(base)
        graph = extend_tunnel_graph(local, base, local, sources.get, lambda _: True)
        [join] = graph.rail_layer_joins
        directed = set(graph.connections("rail"))
        self.assertIn((join.upper, join.lower), directed)
        self.assertNotIn((join.lower, join.upper), directed)
        self.assertEqual(graph.frontiers, ())
        project = lambda lon, lat: np.column_stack((lon * 1e5, lat * 1e5))
        courses = tuple(surface_rail_courses(graph, project))
        [(axis, leads, ways)] = tunnel_rail_courses(graph, project, courses)
        self.assertEqual(ways, {71, 72})
        self.assertEqual(
            [lead.coords[0] for lead in leads], [axis.coords[0], axis.coords[-1]]
        )

    def test_projected_interior_crossing_and_incompatible_gauge_keep_tunnels_separate(
        self,
    ):
        tags = RAIL | {"brunnel": "tunnel", "layer": -1, "gauge": "1435"}
        first = way(71, [(2, 8), (8, 8)], tags)
        deep = tags | {"layer": -2}
        for other in (
            way(72, [(6, 5), (8, 8), (12, 8)], deep),
            way(72, [(8, 8), (14, 8)], deep | {"gauge": "1000"}),
        ):
            with self.subTest(other=other):
                graph = route_graph({WEST: layer(first, other)})
                self.assertEqual(graph.rail_layer_joins, ())

    def test_mapped_tunnel_branch_joins_the_compatible_through_spoke(self):
        track = RAIL | {"brunnel": "tunnel", "layer": -1, "gauge": "1435"}
        through = way(71, [(2, 8), (8, 8), (14, 8)], track | {"oneway": 1})
        branch = track | {"layer": -2, "oneway": 1}
        for coordinate, tags, expected in (
            ((14, 9), branch, True),
            ((14, 9), branch | {"oneway": -1}, False),
            ((14, 9), branch | {"gauge": "1000"}, False),
            ((8, 14), branch, False),
        ):
            with self.subTest(coordinate=coordinate, tags=tags):
                split = way(72, [(8, 8), coordinate], tags)
                graph = route_graph({WEST: layer(through, split)})
                self.assertEqual(len(graph.rail_layer_joins), int(expected))
                if expected:
                    (join,) = graph.rail_layer_joins
                    self.assertTrue(join.to_lower)
                    self.assertFalse(join.to_upper)
                    self.assertEqual(join.upper, graph.paths[0].nodes[1])
                    self.assertEqual(join.lower, graph.paths[1].nodes[0])

    def test_tunnel_context_follows_an_open_cut_across_a_tile_seam(self):
        cut = RAIL | {"layer": -1, "oneway": 1}
        bore = RAIL | {"layer": -2, "brunnel": "tunnel", "oneway": 1}
        west = {
            WEST: layer(
                way(70, [(2, 8), (6, 8)], RAIL), way(71, [(6, 8), (20, 8)], cut)
            )
        }
        east = {
            EAST: layer(
                way(71, [(-4, 8), (8, 8)], cut), way(72, [(8, 8), (14, 8)], bore)
            )
        }
        local = route_graph(west)
        graph = extend_tunnel_graph(local, west, local, east.get, lambda _: True)
        self.assertEqual(graph.seam_pairs, ((1, 2),))
        self.assertEqual(len(graph.rail_cut_links), 2)
        directed = set(graph.connections("rail"))
        for link in graph.rail_cut_links:
            self.assertIn((link.ground, link.structure), directed)
            self.assertNotIn((link.structure, link.ground), directed)

    def test_rail_cut_between_bores_retains_both_mouths_across_a_tile_seam(self):
        cut = RAIL | {"layer": -2, "oneway": 1}
        tunnel = RAIL | {"layer": -1, "brunnel": "tunnel", "oneway": 1}
        west = layer(way(70, [(2, 8), (6, 8)], tunnel), way(71, [(6, 8), (20, 8)], cut))
        east = layer(
            way(71, [(-4, 8), (8, 8)], cut),
            way(72, [(8, 8), (14, 8)], tunnel | {"layer": -3}),
        )

        def project(lon, lat):
            return np.column_stack((lon, lat)) * 1e5

        local = route_graph({WEST: west})
        (partial,) = rail_cutting_sites(local, project)
        self.assertIsNotNone(partial.ports[0])
        self.assertIsNone(partial.ports[1])

        graph = extend_tunnel_graph(
            local, {WEST: west}, local, {EAST: east}.get, lambda _: True
        )
        (full,) = rail_cutting_sites(graph, project)
        (start, end) = full.ports
        self.assertEqual((start.structure.domain[1], end.structure.domain[1]), (-1, -3))
        self.assertEqual((start.ground, end.ground), (full.nodes[0], full.nodes[-1]))
        self.assertEqual(len(full.sources), len(full.axis.coords) - 1)
        self.assertEqual(set().union(*full.sources), {(WEST, 71), (EAST, 71)})
        self.assertEqual(start.exit_modes, {"rail"})
        self.assertEqual(end.enter_modes, {"rail"})
        self.assertFalse(start.enter_modes or end.exit_modes)

    def test_bridge_ground_approach_retains_the_connected_junction_arms(self):
        primary = {"class": "primary"}
        graph = route_graph(
            {
                WEST: layer(
                    way(
                        1, [(2, 8), (5, 8)], primary | {"brunnel": "bridge", "layer": 1}
                    ),
                    way(2, [(5, 8), (8, 8), (14, 8)], primary),
                    way(3, [(8, 8), (12, 12)], {"class": "minor"}),
                    way(4, [(8, 8), (12, 4)], {"class": "minor", "access": "private"}),
                )
            }
        )
        (approach,) = mapped_approaches(
            graph, lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        ).values()
        self.assertEqual(len(approach.junction), 2)
        self.assertEqual({arm.width for arm in approach.junction}, {7.0, 5.5})
        for arm in approach.junction:
            np.testing.assert_array_equal(arm.axis.coords[0], approach.points[-1])

    def test_one_way_bridge_exit_stops_at_the_first_shared_road_junction(self):
        minor = {"class": "minor", "oneway": 1}
        graph = route_graph(
            {
                WEST: layer(
                    way(1, [(2, 8), (5, 8)], minor | {"brunnel": "bridge", "layer": 1}),
                    way(2, [(5, 8), (8, 8)], minor),
                    way(3, [(8, 8), (13, 8)], minor),
                    way(4, [(11, 12), (8, 8)], minor),
                )
            }
        )
        (approach,) = mapped_approaches(
            graph, lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        ).values()
        self.assertTrue(approach.exit)
        self.assertFalse(approach.entry)
        self.assertEqual(len(approach.points), 2)
        self.assertEqual(len(approach.junction), 2)
        self.assertEqual(approach.road.width, 2.75)
        np.testing.assert_array_equal(approach.road.axis.coords, approach.points)
        for arm in approach.junction:
            np.testing.assert_array_equal(arm.axis.coords[0], approach.points[-1])

    def test_ground_approach_retains_lane_width_up_to_the_mapped_change(self):
        trunk = {"class": "trunk", "oneway": 1}
        for tags, paint_count in (({}, 3), ({"lane_markings": "no"}, 0)):
            with self.subTest(tags=tags):
                graph = route_graph(
                    {
                        WEST: layer(
                            way(
                                1,
                                [(2, 8), (5, 8)],
                                trunk | {"brunnel": "bridge", "layer": 1},
                            ),
                            way(
                                2,
                                [(5, 8), (8, 8), (10, 8)],
                                trunk | {"lanes": "3"} | tags,
                            ),
                            way(3, [(10, 8), (12, 8), (14, 8)], trunk | {"lanes": "2"}),
                        )
                    }
                )
                (approach,) = mapped_approaches(
                    graph, lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
                ).values()
                self.assertEqual(approach.marked_road.width, 9.0)
                self.assertEqual(approach.marked_road.paint_lanes, paint_count)
                np.testing.assert_array_equal(
                    np.asarray(approach.marked_road.axis.coords), approach.points[:3]
                )
                self.assertEqual(len(approach.points), 5)

    def test_tile_rounding_gap_at_bridge_ramp_joins_a_unique_directed_road(self):
        bridge = {"class": "primary", "brunnel": "bridge", "layer": 1, "oneway": 1}
        ramp = way(1, [(8, 3), (8, 7)], bridge | {"ramp": 1})
        road = way(2, [(2, 8), (14, 8)], bridge)
        street = way(3, [(14, 8), (15, 8)], {"class": "primary", "oneway": 1})
        graph = route_graph({WEST: layer(ramp, road, street)})
        (join,) = graph.road_bridge_geometry.joins
        original_ramp, original_road, _ = graph.paths
        self.assertEqual(join.original, original_ramp.nodes[-1])
        self.assertNotIn(join.contact, original_road.nodes)
        edges = set(graph.connections("motor"))
        self.assertIn((original_ramp.nodes[0], join.contact), edges)
        self.assertIn((join.contact, original_road.nodes[-1]), edges)
        self.assertNotIn((join.contact, original_ramp.nodes[0]), edges)
        self.assertNotIn((join.contact, original_road.nodes[0]), edges)
        (observed,) = graph.portals
        (derived,) = graph.bridge_road_portals
        self.assertEqual(derived.structure, observed.structure)
        self.assertEqual(derived.structure_next, join.contact.point)
        self.assertEqual(observed.structure_next, original_road.nodes[0].point)

    def test_bridge_ramp_join_rejects_ambiguity_and_different_levels(self):
        bridge = {"class": "primary", "brunnel": "bridge", "layer": 1}
        ramp = way(1, [(8, 3), (8, 7)], bridge | {"ramp": 1})
        upper = way(2, [(2, 8), (14, 8)], bridge | {"layer": 2})
        self.assertIsNone(route_graph({WEST: layer(ramp, upper)}).road_bridge_geometry)
        lower = way(3, [(2, 8), (14, 8)], bridge)
        parallel = way(4, [(2, 7), (14, 7)], bridge)
        self.assertIsNone(
            route_graph({WEST: layer(ramp, lower, parallel)}).road_bridge_geometry
        )

    def test_two_mapped_feeders_share_one_directed_bridge_mouth(self):
        road = ROAD | {"oneway": 1}
        lower = road | {"brunnel": "bridge", "layer": 1}
        upper = road | {"brunnel": "bridge", "layer": 3}
        streets = (
            way(1, [(1, 3), (4, 3)], road),
            way(2, [(1, 13), (4, 13)], road),
        )
        feeders = (
            way(3, [(4, 3), (7, 8)], lower | {"lanes": "1"}),
            way(4, [(4, 13), (7, 8)], lower | {"lanes": "2"}),
        )
        transition = way(5, [(7, 8), (9, 8)], lower | {"lanes": "3"})
        bridge = way(6, [(9, 8), (14, 8)], upper | {"lanes": "3"})
        graph = route_graph({WEST: layer(*streets, *feeders, transition, bridge)})
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        path = next(p for p in graph.paths if p.attributes.domain[1] == 3)
        points = project(*np.asarray([geography(n.point) for n in path.nodes]).T)
        (x, y), (end, _) = points
        outline = shapely.box((x + end) / 2, y - 10, end + 10, y + 10)
        (group,) = mapped_bridge_feeders(
            graph, project, mapped_approaches(graph, project), 3, outline
        )
        self.assertEqual(len(group), 2)
        self.assertEqual(
            {
                tuple(section.count for section in feeder.lane_sections)
                for feeder in group
            },
            {(1, 3), (2, 3)},
        )
        self.assertEqual(len({feeder.axis.coords[0] for feeder in group}), 2)
        self.assertEqual(
            {feeder.axis.coords[-1] for feeder in group}, {tuple(points[-1])}
        )
        one_way_away = way(4, [(7, 8), (4, 13)], lower)
        graph = route_graph(
            {WEST: layer(*streets, feeders[0], one_way_away, transition, bridge)}
        )
        self.assertFalse(
            mapped_bridge_feeders(
                graph, project, mapped_approaches(graph, project), 3, outline
            )
        )

    def test_shared_path_uses_first_deck_edge_between_two_exterior_nodes(self):
        path = {
            "class": "path",
            "subclass": "cycleway",
            "foot": "designated",
            "bicycle": "designated",
        }
        elevated = way(2, [(4, 8), (13, 8)], path | {"brunnel": "bridge", "layer": 1})
        street = way(1, [(1, 8), (4, 8)], path)
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        graph = route_graph({WEST: layer(street, elevated)})
        (portal,) = graph.portals
        start, end = project(
            *np.asarray(
                [geography(portal.structure.point), geography(portal.structure_next)]
            ).T
        )
        x, y = (start + end) / 2
        deck = shapely.box(x - 10, y - 3, x + 10, y + 3)
        ((feeder,),) = mapped_bridge_feeders(
            graph,
            project,
            mapped_approaches(graph, project, mode="bicycle"),
            1,
            deck,
            mode="bicycle",
            include_single=True,
        )
        self.assertLess(feeder.axis.coords[0][0], x - 10)
        self.assertGreater(feeder.axis.coords[-1][0], x - 10)
        self.assertLess(feeder.axis.coords[-1][0], x)
        self.assertLess(feeder.axis.intersection(deck).length, feeder.width)

    def test_shared_path_uses_a_mapped_intermediate_level_with_two_clear_ends(self):
        path = {
            "class": "path",
            "subclass": "cycleway",
            "foot": "designated",
            "bicycle": "designated",
        }
        tagged = way(3, [(7, 8), (14, 8)], path | {"brunnel": "bridge", "layer": 2})
        relay = way(2, [(4, 8), (6, 8), (7, 8)], path | {"layer": 1})
        ground = way(1, [(1, 8), (4, 8)], path)
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        graph = route_graph({WEST: layer(ground, relay, tagged)})
        (portal,) = graph.portals
        (joint,) = graph.bridge_transitions("bicycle")
        self.assertIn((portal.ground, portal.structure), graph.connections("bicycle"))
        self.assertIn((joint.lower, joint.upper), graph.connections("walk"))
        (upper,) = [part for part in graph.paths if part.attributes.domain[1] == 2]
        (start, y), (end, _) = project(
            *np.asarray([geography(n.point) for n in upper.nodes]).T
        )
        outline = shapely.box((start + end) / 2, y - 8, end - 2, y + 8)
        ((feeder,),) = mapped_bridge_feeders(
            graph,
            project,
            mapped_approaches(graph, project, mode="bicycle"),
            2,
            outline,
            mode="bicycle",
            include_single=True,
        )
        self.assertEqual([level for level, _ in feeder.owned_axes], [1, 2])
        for ways in (
            (relay, tagged),
            (
                ground,
                relay,
                tagged,
                way(4, [(7, 8), (12, 9)], path | {"brunnel": "bridge", "layer": 3}),
            ),
            (
                ground,
                tagged,
                way(2, [(4, 8), (7, 8)], path | {"layer": 1, "bicycle": "no"}),
            ),
        ):
            with self.subTest(ways=ways):
                rejected = route_graph({WEST: layer(*ways)})
                self.assertFalse(rejected.bridge_transitions("bicycle"))

    def test_opposite_ramps_trace_to_the_same_deck_cross_section(self):
        road = ROAD | {"oneway": 1}
        bridge = road | {"brunnel": "bridge", "layer": 1}
        trunk = way(
            5, [(7, 8), (9, 8), (15, 8)], ROAD | {"brunnel": "bridge", "layer": 1}
        )
        existing = (
            way(1, [(1, 3), (4, 3)], road),
            way(2, [(4, 13), (1, 13)], road),
            way(3, [(4, 3), (7, 8)], bridge),
            trunk,
            way(6, [(6, 3), (6, 13)], ROAD),
            way(7, [(6, 3), (6, 13)], bridge | {"layer": 2}),
        )
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]

        def head_for(exit_way):
            graph = route_graph({WEST: layer(*existing, exit_way)})
            main = next(path for path in graph.paths if path.source[1] == 5)
            start, end = project(
                *np.asarray(
                    [geography(n.point) for n in (main.nodes[0], main.nodes[-1])]
                ).T
            )
            length = np.linalg.norm(end - start)
            span = WaterSpan(start, (end - start) / length, length, 0, 0)
            return (
                graph,
                mapped_bridgehead_roads(
                    graph,
                    project,
                    mapped_approaches(graph, project),
                    span,
                    1,
                    length / 2,
                    1,
                    10,
                ),
                (start + end) / 2,
            )

        graph, (head,), seat = head_for(way(4, [(7, 8), (4, 13)], bridge))
        self.assertEqual(head.entry.axis.coords[-1], head.trunk.axis.coords[0])
        self.assertEqual(head.exit.axis.coords[-1], head.trunk.axis.coords[0])
        self.assertEqual(len(head.trunk.axis.coords), 3)
        np.testing.assert_allclose(head.trunk.axis.coords[-1], seat)
        self.assertEqual(
            [source[1] for source, _ in lower_bridgehead_roads(graph, project, head)],
            [6],
        )
        _, heads, _ = head_for(way(4, [(4, 13), (7, 8)], bridge))
        self.assertEqual(heads, ())

    def test_bridge_exit_through_a_fork_needs_one_traced_deck_connection(self):
        road = ROAD | {"oneway": 1}
        lower = road | {"brunnel": "bridge", "layer": 1}
        upper = road | {"brunnel": "bridge", "layer": 3}
        ways = (
            way(1, [(3, 8), (7, 8)], upper),
            way(2, [(7, 8), (10, 8), (13, 8)], lower),
            way(3, [(10, 3), (10, 8)], lower),
            way(4, [(13, 8), (15, 8)], road),
        )
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        graph = route_graph({WEST: layer(*ways)})
        deck = next(p for p in graph.paths if p.attributes.domain[1] == 3)
        start, end = project(*np.asarray([geography(n.point) for n in deck.nodes]).T)
        side = end[0] - start[0]
        outline = shapely.box(
            start[0] - 10, start[1] - 2 * side, (start[0] + end[0]) / 2, start[1] + side
        )
        ((exit_lane,),) = mapped_bridge_feeders(
            graph, project, mapped_approaches(graph, project), 3, outline
        )
        self.assertTrue(exit_lane.outbound)
        self.assertTrue(exit_lane.ground.exit)
        self.assertFalse(exit_lane.ground.entry)
        np.testing.assert_array_equal(exit_lane.axis.coords[-1], start)

        branch = (
            way(5, [(3, 3), (7, 3)], upper),
            way(6, [(7, 3), (10, 3)], lower),
        )
        graph = route_graph({WEST: layer(*ways, *branch)})
        self.assertFalse(
            mapped_bridge_feeders(
                graph,
                project,
                mapped_approaches(graph, project),
                3,
                outline,
            )
        )

    def test_directed_bridge_ramp_joins_observed_endpoints_across_layers(self):
        road = ROAD | {"oneway": 1}
        lower = road | {"brunnel": "bridge", "layer": 1}
        upper = road | {"brunnel": "bridge", "layer": 3}
        street = way(1, [(2, 8), (4, 8)], road)
        ramp = way(2, [(4, 8), (7, 8)], lower)
        approach = way(3, [(7, 8), (9, 8)], lower)
        deck = way(4, [(9, 8), (14, 8)], upper)
        overpass = way(
            5, [(9, 3), (9, 8), (9, 14)], ROAD | {"brunnel": "bridge", "layer": 2}
        )
        graph = route_graph({WEST: layer(street, ramp, approach, deck, overpass)})
        (joint,) = graph.bridge_joints
        edges = set(graph.connections("motor"))
        self.assertIn((joint.lower, joint.upper), edges)
        self.assertNotIn((joint.upper, joint.lower), edges)
        self.assertNotIn((graph.paths[-1].nodes[1], joint.upper), edges)
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        (mapped,) = mapped_bridge_ramps(
            graph, project, mapped_approaches(graph, project)
        ).values()
        self.assertEqual(mapped.layer, 1)
        self.assertEqual(len(mapped.points), 3)
        self.assertTrue(mapped.entry)
        self.assertFalse(mapped.exit)
        fork = way(6, [(8, 5), (9, 8)], lower)
        self.assertFalse(
            route_graph({WEST: layer(street, ramp, approach, deck, fork)}).bridge_joints
        )

    def test_opposite_one_way_bridge_legs_join_one_bidirectional_deck(self):
        ramp = ROAD | {"brunnel": "bridge", "layer": 1, "oneway": 1}
        trunk = ROAD | {"brunnel": "bridge", "layer": 2}
        entering = way(1, [(3, 7), (8, 8)], ramp)
        leaving = way(2, [(8, 8), (3, 9)], ramp)
        deck = way(3, [(8, 8), (14, 8)], trunk)
        lower_road = way(4, [(5, 4), (5, 12)], ROAD)
        incoming = way(5, [(1, 6), (3, 7)], ROAD | {"oneway": 1})
        outgoing = way(6, [(3, 9), (1, 10)], ROAD | {"oneway": 1})
        graph = route_graph(
            {WEST: layer(entering, leaving, deck, lower_road, incoming, outgoing)}
        )
        self.assertEqual(len(graph.bridge_joints), 2)
        enter = next(joint for joint in graph.bridge_joints if joint.to_upper)
        leave = next(joint for joint in graph.bridge_joints if joint.to_lower)
        self.assertEqual(enter.lower, leave.lower)
        self.assertEqual(enter.upper, leave.upper)
        self.assertNotEqual(enter.lower_next, leave.lower_next)
        edges = list(graph.connections("motor"))
        self.assertEqual(edges.count((enter.lower, enter.upper)), 1)
        self.assertEqual(edges.count((leave.upper, leave.lower)), 1)
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        approaches = mapped_approaches(graph, project)
        self.assertEqual(len(approaches), 2)
        self.assertFalse(mapped_bridge_ramps(graph, project, approaches))

        for other in (
            way(2, [(3, 9), (8, 8)], ramp),
            way(2, [(8, 8), (13, 9)], ramp),
        ):
            with self.subTest(other=other):
                graph = route_graph({WEST: layer(entering, other, deck, lower_road)})
                self.assertFalse(graph.bridge_joints)

    def test_one_way_bridge_fork_connects_across_observed_levels(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                road = ROAD | {"oneway": direction, "brunnel": "bridge"}
                trunk = way(1, [(3, 8), (8, 8)], road | {"layer": 1})
                upper = road | {"layer": 3}
                straight = way(2, [(8, 8), (14, 7)], upper)
                branch = way(3, [(8, 8), (14, 10)], upper)
                graph = route_graph({WEST: layer(trunk, straight, branch)})
                (joint,) = graph.bridge_joints
                self.assertEqual(
                    (joint.to_upper, joint.to_lower), (direction == 1, direction == -1)
                )
                edges = set(graph.connections("motor"))
                expected = (joint.lower, joint.upper)
                if direction == -1:
                    expected = expected[::-1]
                self.assertIn(expected, edges)
                self.assertNotIn(expected[::-1], edges)

                for other in (
                    way(3, [(8, 8), (14, 10)], upper | {"oneway": -direction}),
                    way(3, [(8, 8), (8, 14)], upper),
                ):
                    invalid = route_graph({WEST: layer(trunk, straight, other)})
                    self.assertFalse(invalid.bridge_joints)

    def test_bridge_merge_keeps_both_one_way_legs_on_source_layer_zero(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                lower = ROAD | {"brunnel": "bridge", "layer": 0, "oneway": direction}
                first = way(1, [(3, 7), (8, 8)], lower)
                second = way(2, [(3, 9), (8, 8)], lower)
                higher = way(3, [(8, 8), (14, 8)], lower | {"layer": 1})
                graph = route_graph({WEST: layer(first, second, higher)})
                a, b = graph.bridge_joints
                self.assertNotEqual(a.lower_next, b.lower_next)
                self.assertEqual(a.lower, b.lower)
                self.assertEqual(a.upper, b.upper)
                expected = (a.lower, a.upper)
                if direction == -1:
                    expected = expected[::-1]
                edges = list(graph.connections("motor"))
                self.assertEqual(edges.count(expected), 1)
                self.assertNotIn(expected[::-1], edges)

                reversed_leg = way(2, [(3, 9), (8, 8)], lower | {"oneway": -direction})
                self.assertFalse(
                    route_graph(
                        {WEST: layer(first, reversed_leg, higher)}
                    ).bridge_joints
                )
                surface = way(4, [(7, 3), (8, 8)], ROAD)
                self.assertFalse(
                    route_graph(
                        {WEST: layer(first, second, higher, surface)}
                    ).bridge_joints
                )

    def test_one_way_deck_branch_keeps_the_lower_through_carriageway(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                lower = ROAD | {"brunnel": "bridge", "layer": 2, "oneway": direction}
                receiver = way(1, [(8, 8), (3, 8)], lower)
                stock = way(2, [(13, 9), (8, 8)], lower)
                branch = way(3, [(14, 8), (8, 8)], lower | {"layer": 3})
                graph = route_graph({WEST: layer(receiver, stock, branch)})
                (joint,) = graph.bridge_joints
                self.assertEqual(
                    (joint.to_upper, joint.to_lower), (direction < 0, direction > 0)
                )
                receive, stock_path = graph.paths[:2]
                self.assertEqual(joint.lower_next, receive.nodes[-1].point)
                edges = set(graph.connections("motor"))
                link = (joint.upper, joint.lower)
                through = (stock_path.nodes[0], joint.lower)
                if direction < 0:
                    link, through = link[::-1], through[::-1]
                self.assertIn(link, edges)
                self.assertNotIn(link[::-1], edges)
                self.assertIn(through, edges)

                elbow = way(2, [(8, 14), (8, 8)], lower)
                other_level = way(3, [(8, 3), (8, 8)], lower | {"layer": 3})
                for invalid in (
                    (receiver, elbow, branch),
                    (receiver, stock, other_level),
                ):
                    self.assertFalse(route_graph({WEST: layer(*invalid)}).bridge_joints)

    def test_outgoing_rail_legs_at_a_deck_end_stay_separate(self):
        stock = way(1, [(32, 32), (96, 32)], RAIL)
        branch = way(2, [(32, 32), (96, 48)], RAIL | {"service": "crossover"})
        deck = way(3, [(6, 32), (32, 32)], RAIL | {"brunnel": "bridge", "layer": 1})
        graph = route_graph({WEST: layer(stock, branch, deck, extent=128)})
        stock_path, branch_path = [
            path for path in graph.paths if not path.attributes.domain[2]
        ]
        [shared] = set(stock_path.nodes).intersection(branch_path.nodes)
        self.assertFalse(graph.portals)
        chains = tuple(surface_rail_chains(graph))
        self.assertEqual(
            {frozenset(chain) for chain in chains},
            {frozenset(path.nodes) for path in (stock_path, branch_path)},
        )
        self.assertTrue(all(shared in (chain[0], chain[-1]) for chain in chains))

    def test_a_directed_road_continues_across_a_quantized_tile_seam(self):
        reverse = ROAD | {"oneway": -1}
        west = way(72, [(4, 4), (14, 4), (20, 5)], reverse)
        east = way(72, [(-5, 4), (5, 5), (10, 5)], reverse)
        graph = route_graph({WEST: layer(west), EAST: layer(east)})
        self.assertEqual(graph.seam_pairs, ((0, 1),))
        self.assertEqual(graph.frontiers, ())
        a, b = graph.paths
        seam = a.nodes[-1]
        self.assertEqual(seam.point[0], EAST[1] * (WORLD_CELLS >> EAST[0]))
        self.assertEqual(seam, b.nodes[0])
        self.assertNotEqual(seam.point[1], a.nodes[-2].point[1])
        edges = set(graph.connections("motor"))
        self.assertIn((b.nodes[1], seam), edges)
        self.assertIn((seam, a.nodes[-2]), edges)
        self.assertNotIn((seam, b.nodes[1]), edges)
        self.assertIn((seam, b.nodes[1]), set(graph.connections("walk")))
        self.assertEqual(graph, route_graph({EAST: layer(east), WEST: layer(west)}))

    def test_unverified_or_ambiguous_seam_does_not_connect(self):
        west = way(72, [(4, 4), (20, 4)], ROAD)
        east = way(73, [(-4, 4), (6, 4)], ROAD)
        graph = route_graph({WEST: layer(west), EAST: layer(east)})
        self.assertEqual(graph.seam_pairs, ())
        self.assertEqual(len(graph.frontiers), 2)
        self.assertNotEqual(graph.paths[0].nodes[-1], graph.paths[1].nodes[0])
        parallel = way(72, [(-4, 5), (7, 5)], ROAD)
        same_way = east | {"id": 72}
        graph = route_graph({WEST: layer(west), EAST: layer(same_way, parallel)})
        self.assertEqual(graph.seam_pairs, ())
        self.assertEqual(len(graph.frontiers), 3)
        self.assertEqual(
            graph, route_graph({EAST: layer(parallel, same_way), WEST: layer(west)})
        )

    def test_same_rail_tunnel_survives_oblique_quantization_at_a_seam(self):
        tunnel = RAIL | {"brunnel": "tunnel", "layer": -2}
        west = layer(way(72, [(3867, -64), (4160, 2052)], tunnel), extent=4096)
        east = way(72, [(-64, 1129), (303, 3780)], tunnel)
        graph = route_graph({WEST: west, EAST: layer(east, extent=4096)})
        self.assertEqual(graph.seam_pairs, ((0, 1),))
        left, right = graph.paths
        self.assertEqual(left.nodes[-1], right.nodes[0])
        self.assertIn((left.nodes[-1], right.nodes[-1]), graph.connections("rail"))

        # Nearby segments with a different identity, a different tangent or two
        # credible continuations are insufficient evidence for the wider window.
        different = east | {"id": 73}
        divergent = way(72, [(-64, 1050), (303, 4154)], tunnel)
        ambiguous = way(72, [(-64, 1130), (303, 3781)], tunnel)
        for candidates in ((different,), (divergent,), (east, ambiguous)):
            with self.subTest(candidates=candidates):
                other = route_graph({WEST: west, EAST: layer(*candidates, extent=4096)})
                self.assertFalse(other.seam_pairs)
                self.assertTrue(other.frontiers)

    def test_shared_buffer_segment_connects_a_road_with_different_tile_ids(self):
        west = way(72, [(2, 4), (13, 4), (22, 5)], ROAD)
        east = way(73, [(-3, 4), (6, 5), (9, 6)], ROAD)
        graph = route_graph({WEST: layer(west), EAST: layer(east)})
        self.assertEqual(graph.seam_pairs, ((0, 1),))
        self.assertEqual(graph.paths[0].nodes[-1], graph.paths[1].nodes[0])
        self.assertEqual(graph.frontiers, ())
        lower = east | {"properties": ROAD | {"brunnel": "tunnel", "layer": -1}}
        separated = route_graph({WEST: layer(west), EAST: layer(lower)})
        self.assertEqual(separated.seam_pairs, ())
        self.assertEqual(len(separated.frontiers), 2)

    def test_differently_clipped_buffers_join_at_a_retained_anchor(self):
        reverse = ROAD | {"oneway": -1}
        west = way(72, [(2, 4), (20, 4)], reverse)
        east = way(73, [(-5, 4), (4, 4)], reverse)
        graph = route_graph({WEST: layer(west), EAST: layer(east)})
        self.assertEqual(graph.seam_pairs, ((0, 1),))
        left, right = graph.paths
        seam = left.nodes[-1]
        self.assertEqual(seam, right.nodes[0])
        self.assertEqual(
            set(graph.connections("motor")),
            {(right.nodes[-1], seam), (seam, left.nodes[0])},
        )
        reversed_geometry = way(73, [(4, 4), (-5, 4)], reverse)
        self.assertFalse(
            route_graph({WEST: layer(west), EAST: layer(reversed_geometry)}).seam_pairs
        )

    def test_bridge_seam_uses_the_full_asymmetric_buffer_baseline(self):
        for route in (ROAD, RAIL):
            tags = route | {"brunnel": "bridge", "layer": 1}
            west = layer(way(72, [(4, 12), (34, 12)], tags), extent=32)
            east = way(73, [(-16, 12), (14, 12)], tags)
            parallel = way(74, [(-16, 13), (14, 13)], tags)
            with self.subTest(route=route):
                graph = route_graph({WEST: west, EAST: layer(east, extent=32)})
                self.assertEqual(graph.seam_pairs, ((0, 1),))
                self.assertEqual(graph.paths[0].nodes[-1], graph.paths[1].nodes[0])
                ambiguous = route_graph(
                    {WEST: west, EAST: layer(east, parallel, extent=32)}
                )
                self.assertFalse(ambiguous.seam_pairs)

    def test_long_overlapping_tram_buffers_need_a_unique_same_level_peer(self):
        tram = {"class": "transit", "subclass": "tram"}
        west = layer(way(72, [(6, 12), (45, 12)], tram), extent=32)
        east = way(73, [(-13, 12), (14, 12)], tram)
        parallel = way(74, [(-12, 13), (13, 13)], tram)
        graph = route_graph({WEST: west, EAST: layer(east, extent=32)})
        self.assertEqual(graph.seam_pairs, ((0, 1),))
        self.assertEqual(graph, route_graph({EAST: layer(east, extent=32), WEST: west}))
        self.assertFalse(
            route_graph({WEST: west, EAST: layer(east, parallel, extent=32)}).seam_pairs
        )
        elevated = east | {"properties": tram | {"layer": 1}}
        crossing = way(73, [(-13, 10), (13, 14)], tram)
        for candidate in (elevated, crossing):
            with self.subTest(candidate=candidate):
                self.assertFalse(
                    route_graph(
                        {WEST: west, EAST: layer(candidate, extent=32)}
                    ).seam_pairs
                )

    def test_buffer_match_does_not_override_ambiguous_source_id(self):
        west = layer(way(72, [(6, 12), (45, 12)], ROAD), extent=32)
        near = way(72, [(-5, 12), (7, 12)], ROAD)
        other = way(72, [(-6, 13), (8, 13)], ROAD)
        weak = way(73, [(-13, 12), (14, 12)], ROAD)
        graph = route_graph({WEST: west, EAST: layer(near, other, weak, extent=32)})
        self.assertFalse(graph.seam_pairs)
        self.assertEqual(len(graph.frontiers), 4)

    def test_ballast_routes_follow_the_node_identity_at_tile_edges(self):
        west = way(72, [(2, 4), (20, 4)], RAIL)
        east = way(73, [(-5, 4), (4, 4)], RAIL)
        graphs = [
            route_graph({WEST: layer(west), EAST: layer(east)}),
            route_graph(
                {WEST: layer(west), EAST: layer(way(73, [(-5, 4), (5, 4)], RAIL))}
            ),
        ]
        for graph, expected in zip(graphs, (1, 2), strict=True):
            routes = tuple(
                surface_rail_lines(graph, lambda x, y: np.column_stack((x, y)))
            )
            self.assertEqual(len(routes), expected)

    def test_at_grade_contact_and_layer_separation(self):
        road = way(1, [(2, 8), (8, 8), (14, 8)], ROAD)
        rail = way(2, [(8, 2), (8, 8), (8, 14)], RAIL)
        bridge = way(3, [(4, 5), (8, 8), (12, 11)], ROAD | {"brunnel": "bridge"})
        subway = way(4, [(9, 3), (8, 8), (7, 15)], RAIL | {"layer": -1})
        graph = route_graph({WEST: layer(road, rail, bridge, subway)})
        (contact,) = graph.contacts
        nodes = [path.nodes[1] for path in graph.paths]
        self.assertEqual(set(nodes), {contact.road, contact.rail, nodes[2], nodes[3]})
        self.assertEqual(len(set(nodes)), 4)
        self.assertEqual(len({n.point for n in nodes}), 1)
        without_vertex = way(2, [(8, 2), (8, 14)], RAIL)
        self.assertEqual(route_graph({WEST: layer(road, without_vertex)}).contacts, ())

    def test_split_surface_ways_share_alignment_only_with_both_neighbours(self):
        left, centre, right = (2, 8), (8, 8), (14, 8)
        roads = [way(1, [left, centre], ROAD), way(2, [centre, right], ROAD)]
        tracks = [way(3, [centre, left], RAIL), way(4, [centre, right], RAIL)]
        duplicate = way(5, [left, centre], RAIL)
        self.assertFalse(route_graph({WEST: layer(*roads, tracks[0], duplicate)}).contacts)
        (contact,) = route_graph({WEST: layer(*roads, *tracks, duplicate)}).contacts
        self.assertTrue(contact.shared_alignment)
        branch = way(6, [(8, 2), centre], ROAD)
        (crossing,) = route_graph({WEST: layer(*tracks, *roads, branch)}).contacts
        self.assertEqual(crossing.road, contact.road)
        self.assertEqual(crossing.rail, contact.rail)
        self.assertFalse(crossing.shared_alignment)

    def test_parallel_tram_tunnel_courses_use_their_own_surface_tracks(self):
        tram = {"class": "transit", "subclass": "tram"}
        buried = {"layer": -1, "brunnel": "tunnel"}
        graph = route_graph(
            {
                WEST: layer(
                    way(1, [(1, 6), (4, 6)], tram),
                    way(2, [(4, 6), (8, 6)], tram | buried),
                    way(3, [(8, 6), (12, 6)], tram | buried),
                    way(4, [(12, 6), (15, 6)], tram),
                    way(5, [(1, 9), (4, 9)], tram),
                    way(6, [(4, 9), (12, 9)], tram | buried),
                    way(7, [(12, 9), (15, 9)], tram),
                    way(8, [(8, 2), (8, 6), (8, 9), (8, 14)], RAIL),
                    way(9, [(1, 12), (4, 12)], tram),
                    way(10, [(4, 12), (12, 12)], tram | buried),
                )
            }
        )

        def project(lon, lat):
            return np.column_stack((lon * 1e5, lat * 1e5))

        surface = tuple(
            surface_rail_courses(graph, project, kind="transit", mode="tram")
        )
        courses = tuple(tunnel_rail_courses(graph, project, surface, mode="tram"))
        self.assertEqual(len(courses), 2)
        self.assertEqual(
            {frozenset(ids) for _, _, ids in courses},
            {frozenset({2, 3}), frozenset({6})},
        )
        for axis, (entry, exit), _ in courses:
            self.assertEqual(entry.coords[0], axis.coords[0])
            self.assertEqual(exit.coords[0], axis.coords[-1])
            self.assertTrue(entry.touches(axis))
            self.assertTrue(exit.touches(axis))
        self.assertFalse(tuple(tunnel_rail_courses(graph, project, surface)))

    def test_tunnel_portals_keep_direction_and_leave_the_overhead_road_separate(self):
        one_way = ROAD | {"oneway": 1}
        a = way(1, [(2, 8), (5, 8)], one_way)
        tunnel = way(2, [(5, 8), (8, 8), (11, 8)], one_way | {"brunnel": "tunnel"})
        b = way(3, [(11, 8), (14, 8)], one_way)
        overhead = way(4, [(8, 3), (8, 8), (8, 13)], ROAD)
        graph = route_graph({WEST: layer(a, tunnel, b, overhead)})
        self.assertEqual(len(graph.portals), 2)
        first, last = graph.portals
        self.assertEqual(first.enter_modes & {"motor"}, {"motor"})
        self.assertNotIn("motor", first.exit_modes)
        self.assertEqual(last.exit_modes & {"motor"}, {"motor"})
        self.assertNotIn("motor", last.enter_modes)
        edges = set(graph.connections("motor"))
        self.assertIn((first.ground, first.structure), edges)
        self.assertIn((last.structure, last.ground), edges)
        self.assertNotIn((first.structure, first.ground), edges)
        self.assertNotIn((graph.paths[1].nodes[1], graph.paths[3].nodes[1]), edges)

    def test_bridge_mouth_with_ambiguous_or_blocked_approaches_stays_open(self):
        bridge = way(1, [(7, 8), (14, 8)], ROAD | {"brunnel": "bridge", "layer": 1})
        a = way(2, [(2, 4), (7, 8)], ROAD)
        b = way(3, [(2, 12), (7, 8)], ROAD)
        self.assertEqual(route_graph({WEST: layer(bridge, a, b)}).portals, ())
        blocked = a | {"properties": ROAD | {"access": "private"}}
        self.assertEqual(route_graph({WEST: layer(bridge, blocked)}).portals, ())
        self.assertEqual(len(route_graph({WEST: layer(bridge, a)}).portals), 1)

    def test_directed_bridge_ramp_fork_preserves_both_mapped_arms(self):
        stem = [(14, 8), (7, 8)]
        arms = ([(7, 8), (2, 4)], [(7, 8), (2, 12)])
        for direction in (1, -1):
            ramp = ROAD | {"ramp": 1, "oneway": direction}
            bridge = ramp | {"brunnel": "bridge", "layer": 1}
            graph = route_graph(
                {
                    WEST: layer(
                        way(1, stem, bridge),
                        *(way(i, a, ramp) for i, a in enumerate(arms, 2)),
                    )
                }
            )
            (fork,) = graph.road_bridge_forks
            self.assertEqual(fork.leaves_bridge, direction == 1)
            edges = set(graph.connections("motor"))
            edge = (fork.structure, fork.ground)[::direction]
            self.assertIn(edge, edges)
            self.assertNotIn(edge[::-1], edges)
            self.assertEqual(
                set(fork.ground_spokes),
                {
                    b.point
                    for a, b in (e[::direction] for e in edges)
                    if a == fork.ground
                },
            )
            self.assertEqual(graph.portals, ())

    def test_bridge_ramp_fork_requires_ramp_evidence_and_one_bridge(self):
        ramp = ROAD | {"ramp": 1, "oneway": 1}
        bridge = ramp | {"brunnel": "bridge", "layer": 1}
        stem = way(1, [(14, 8), (7, 8)], bridge)
        first = way(2, [(7, 8), (2, 4)], ramp)
        for tags in (ROAD | {"oneway": 1}, ramp | {"oneway": 0}):
            graph = route_graph(
                {WEST: layer(stem, first, way(3, [(7, 8), (2, 12)], tags))}
            )
            self.assertEqual(graph.road_bridge_forks, ())

        second = way(3, [(7, 8), (2, 12)], ramp)
        other = way(4, [(15, 9), (7, 8)], bridge | {"layer": 2})
        graph = route_graph({WEST: layer(stem, first, second, other)})
        self.assertEqual(graph.road_bridge_forks, ())

    def test_shared_bridge_mouth_requires_two_compatible_motor_arms(self):
        road = ROAD | {"oneway": 1}
        bridge = road | {"brunnel": "bridge", "layer": 1}
        stem = way(1, [(2, 8), (7, 8)], road)
        first = way(2, [(7, 8), (14, 7)], bridge)
        second = [(7, 8), (14, 11)]
        two_way = way(3, second, bridge | {"oneway": 0})
        wrong_way = way(3, second, bridge | {"oneway": -1})
        other_level = way(4, [(7, 8), (14, 13)], bridge | {"layer": 2})
        forward = way(3, second, bridge)
        for ways in (
            (stem, first, two_way),
            (stem, first, wrong_way),
            (stem, first, forward, other_level),
        ):
            graph = route_graph({WEST: layer(*ways)})
            self.assertFalse(any(p.second_structure_next for p in graph.portals))

    def test_one_way_bridge_continues_into_two_branches_of_its_road_class(self):
        road = ROAD | {"oneway": 1}
        stem = way(1, [(14, 8), (7, 8)], road | {"brunnel": "bridge", "layer": 1})
        main = way(2, [(7, 8), (2, 8)], road)
        for tags, expected in (
            (road | {"ramp": 1}, True),
            (road | {"class": "minor"}, False),
            (road | {"oneway": 0}, False),
        ):
            branch = way(3, [(7, 8), (2, 12)], tags)
            graph = route_graph({WEST: layer(stem, main, branch)})
            self.assertEqual(len(graph.road_bridge_forks), int(expected))
            if expected:
                (fork,) = graph.road_bridge_forks
                edges = set(graph.connections("motor"))
                self.assertTrue(fork.leaves_bridge)
                self.assertIn((fork.structure, fork.ground), edges)
                self.assertNotIn((fork.ground, fork.structure), edges)

    def test_layered_road_connects_the_bridge_and_ground_with_source_directions(self):
        for direction in (1, -1, 0):
            tagged = ROAD | {"oneway": direction}
            layered = tagged | {"layer": 1}
            graph = route_graph(
                {
                    WEST: layer(
                        way(1, [(1, 8), (5, 8)], layered | {"brunnel": "bridge"}),
                        way(2, [(5, 8), (7, 8)], layered),
                        way(3, [(7, 8), (11, 7)], layered),
                        way(4, [(11, 7), (14, 7)], tagged),
                    )
                }
            )
            (relay,) = graph.road_bridge_relays
            self.assertEqual(len(relay.course), 3)
            self.assertEqual(relay.course[-1].domain, ("land", 1, "", "", False))
            self.assertEqual(relay.bridge.domain[2], "bridge")
            self.assertEqual(relay.terminal.domain[1], 0)
            edges = set(graph.connections("motor"))
            outbound = (
                (relay.bridge, relay.course[0]),
                (relay.course[-1], relay.terminal),
            )
            for edge in outbound:
                self.assertEqual(edge in edges, direction >= 0)
                self.assertEqual(edge[::-1] in edges, direction <= 0)

    def test_motorway_continues_between_same_level_bridge_ends(self):
        raised = ROAD | {"class": "motorway", "layer": 1, "oneway": 1}
        bridge = raised | {"brunnel": "bridge"}
        first = way(1, [(1, 8), (5, 8)], bridge)
        connector = way(2, [(5, 8), (8, 8), (11, 8)], raised)
        last = way(3, [(11, 8), (15, 8)], bridge)
        graph = route_graph({WEST: layer(first, connector, last)})
        mapped = {path.source[1]: path for path in graph.paths}
        joined = {path.source[1]: path for path in graph.bridge_road_paths}
        self.assertEqual(mapped[2].attributes.domain[2], "")
        self.assertEqual(joined[2].attributes.tags, mapped[2].attributes.tags)
        self.assertEqual(joined[2].nodes[0], joined[1].nodes[-1])
        self.assertEqual(joined[2].nodes[-1], joined[3].nodes[0])
        self.assertNotIn(tuple(joined[2].nodes[:2][::-1]), graph.connections("motor"))

        for ways in (
            (first, connector, way(3, [(11, 8), (15, 8)], bridge | {"layer": 2})),
            (first, connector, way(3, [(11, 8), (15, 8)], bridge | {"oneway": -1})),
            (first, connector, last, way(4, [(8, 8), (8, 12)], raised)),
        ):
            graph = route_graph({WEST: layer(*ways)})
            path = next(p for p in graph.bridge_road_paths if p.source[1] == 2)
            self.assertEqual(path.attributes.domain[2], "")

    def test_motorway_tunnel_reaches_bridge_through_a_mapped_layered_ramp(self):
        for direction in (-1, 1):
            tags = ROAD | {"class": "motorway", "oneway": direction, "ramp": 1}
            tunnel = way(1, [(1, 8), (5, 8)], tags | {"layer": -1, "brunnel": "tunnel"})
            ramp = way(2, [(5, 8), (8, 8), (11, 8)], tags | {"layer": 1})
            bridge = way(
                3, [(11, 8), (15, 8)], tags | {"layer": 1, "brunnel": "bridge"}
            )
            graph = route_graph({WEST: layer(tunnel, ramp, bridge)})
            self.assertFalse(graph.road_bridge_relays)
            self.assertFalse(graph.portals)
            (relay,) = graph.road_tunnel_relays
            edges = set(graph.connections("motor"))
            self.assertEqual(relay.terminal.domain[2], "tunnel")
            self.assertEqual(relay.bridge.domain[2], "bridge")
            for edge in (
                (relay.terminal, relay.course[-1]),
                (relay.course[0], relay.bridge),
            ):
                self.assertEqual(edge in edges, direction == 1)
                self.assertEqual(edge[::-1] in edges, direction == -1)
            self.assertNotIn((relay.terminal, relay.bridge), edges)
            self.assertFalse(set(relay.connections("walk")))

    def test_motorway_tunnel_relay_rejects_unproven_transitions(self):
        tags = ROAD | {"class": "motorway", "oneway": 1, "ramp": 1}
        buried = tags | {"layer": -1, "brunnel": "tunnel"}
        tunnel = way(1, [(1, 8), (5, 8)], buried)
        ramp = way(2, [(5, 8), (11, 8)], tags | {"layer": 1})
        bridge = way(3, [(11, 8), (15, 8)], tags | {"layer": 1, "brunnel": "bridge"})
        for other_tunnel, extra in (
            (way(1, [(1, 8), (5, 9)], buried), ()),
            (way(1, [(8, 10), (5, 8)], buried), ()),
            (way(1, [(1, 8), (5, 8)], buried | {"oneway": -1}), ()),
            (tunnel, (way(4, [(1, 10), (5, 8)], buried | {"layer": -2}),)),
            (tunnel, (way(4, [(1, 10), (5, 8)], buried),)),
        ):
            with self.subTest(tunnel=other_tunnel, extra=extra):
                graph = route_graph({WEST: layer(other_tunnel, ramp, bridge, *extra)})
                self.assertFalse(graph.road_tunnel_relays)

    def test_layered_road_requires_an_unbranched_relay_at_the_same_level(self):
        bridge = way(1, [(1, 8), (5, 8)], ROAD | {"layer": 1, "brunnel": "bridge"})
        approach = way(2, [(5, 8), (8, 8), (11, 8)], ROAD | {"layer": 1})
        ground = way(3, [(11, 8), (15, 8)], ROAD)
        spur = way(4, [(8, 8), (9, 11)], ROAD | {"layer": 1})
        other_level = approach | {"properties": ROAD | {"layer": 2}}
        for ways in ((bridge, approach, spur, ground), (bridge, other_level, ground)):
            graph = route_graph({WEST: layer(*ways)})
            self.assertFalse(graph.road_bridge_relays)

    def test_lower_layer_connector_requires_a_unique_bridge_and_ground_receiver(self):
        one_way = ROAD | {"oneway": 1}
        bridge = way(1, [(1, 8), (5, 8)], one_way | {"layer": 1, "brunnel": "bridge"})
        connector = way(2, [(5, 8), (9, 8)], one_way | {"layer": -1})
        receiving = way(3, [(9, 8), (14, 7)], one_way)
        graph = route_graph({WEST: layer(bridge, connector, receiving)})
        (relay,) = graph.road_bridge_relays
        self.assertEqual(relay.course[0].domain[1], -1)
        self.assertEqual(relay.ground_next, graph.paths[2].nodes[-1].point)
        edges = set(graph.connections("motor"))
        self.assertIn((relay.bridge, relay.course[0]), edges)
        self.assertIn((relay.course[-1], relay.terminal), edges)
        self.assertNotIn((relay.course[0], relay.bridge), edges)
        reflected = tuple(
            row
            | {
                "geometry": row["geometry"]
                | {
                    "coordinates": [
                        (16 - x, y) for x, y in row["geometry"]["coordinates"]
                    ]
                }
            }
            for row in (bridge, connector, receiving)
        )
        self.assertEqual(
            len(route_graph({WEST: layer(*reflected)}).road_bridge_relays), 1
        )
        other = way(4, [(1, 10), (5, 8)], one_way | {"layer": 2, "brunnel": "bridge"})
        spur = way(5, [(9, 8), (14, 9)], one_way)
        for ways in (
            (bridge, connector),
            (bridge, connector, receiving, other),
            (bridge, connector, receiving, spur),
        ):
            self.assertFalse(route_graph({WEST: layer(*ways)}).road_bridge_relays)

    def test_layered_cycleway_connects_only_in_its_mapped_direction(self):
        cycleway = {"class": "path", "subclass": "cycleway", "foot": "no", "oneway": 1}
        bridge = cycleway | {"brunnel": "bridge"}
        graph = route_graph(
            {
                WEST: layer(
                    way(1, [(1, 7), (5, 7)], cycleway),
                    way(2, [(5, 7), (9, 7)], bridge | {"layer": 1}),
                    way(3, [(9, 7), (14, 7)], bridge | {"layer": 2}),
                )
            }
        )
        (joint,) = graph.bridge_transitions("bicycle")
        edges = set(graph.connections("bicycle"))
        self.assertIn((joint.lower, joint.upper), edges)
        self.assertNotIn((joint.upper, joint.lower), edges)
        self.assertFalse(graph.bridge_transitions("walk"))
        project = lambda lon, lat: np.c_[lon * 1e5, lat * 1e5]
        (ramp,) = mapped_bridge_ramps(
            graph,
            project,
            mapped_approaches(graph, project, mode="bicycle"),
            mode="bicycle",
        ).values()
        self.assertTrue(ramp.entry)
        self.assertFalse(ramp.exit)

    def test_access_and_construction_keep_source_evidence(self):
        tags = ROAD | {"access": "private", "foot": "yes", "horse": "no"}
        private = way(1, [(2, 8), (8, 8)], tags)
        unfinished = way(2, [(8, 8), (14, 8)], {"class": "secondary_construction"})
        graph = route_graph({WEST: layer(private, unfinished)})
        self.assertEqual(tuple(graph.connections("motor")), ())
        self.assertEqual(len(tuple(graph.connections("walk"))), 2)
        self.assertEqual(dict(graph.paths[0].attributes.tags), tags)
        self.assertEqual(graph.paths[1].attributes.kind, "secondary_construction")
        self.assertFalse(graph.paths[1].attributes.public_modes)

    def test_bus_access_preserves_a_restricted_approach_direction(self):
        tags = {"class": "busway", "access": "no", "oneway": 1}
        for permissions, allowed in (
            ({"psv": "yes"}, True),
            ({"psv": "yes", "bus": "no"}, False),
            ({"psv": "no", "bus": "designated"}, True),
            ({}, False),
        ):
            with self.subTest(permissions=permissions):
                graph = route_graph(
                    {WEST: layer(way(1, [(2, 8), (8, 8)], tags | permissions))}
                )
                (approach,) = graph.paths
                self.assertEqual(
                    tuple(graph.connections("bus")),
                    (tuple(approach.nodes),) if allowed else (),
                )
                self.assertFalse(tuple(graph.connections("motor")))


if __name__ == "__main__":
    unittest.main()
