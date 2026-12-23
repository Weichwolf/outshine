import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

import numpy as np
import shapely
from outshine.architecture.transport.bridge_banks import (
    APPROACH_BANK_GRADE,
    BankSlope,
    RoadBankContact,
    _bank_breaks,
    approach_banks,
    bank_protection,
    bank_rim,
    fit_approach_bank,
    refine_bank_surface,
    road_approach_banks,
)
from outshine.architecture.transport.bridge_junctions import (
    bridge_bank_fitter,
    bridge_routes,
    patch_mesh,
)
from outshine.architecture.transport.bridge_lane_layout import network_lane_paint
from outshine.architecture.transport.bridge_passages import (
    CLEARANCE_M,
    FLOOR_ABOVE_WATER_M,
    MAXIMUM_GRADE,
    Passage,
    PassageRoute,
    _retry_parallel_banks,
    bridge_terrain,
    fit_bridge_levels,
    fit_water_clearance,
    floor_mesh,
    passage_routes,
    solve_profiles,
)
from outshine.architecture.transport.bridges import (
    WaterCrossing,
    plan_water_crossings,
    slab,
)
from outshine.architecture.transport.cycleway_approaches import (
    cycleway_approaches,
    fit_cycleway,
)
from outshine.architecture.transport.fitted_paths import FittedPath
from outshine.architecture.transport.passage_pavement import (
    GroundSections,
    sample_profile,
)
from outshine.architecture.transport.pedestrian_bridge_clearance import (
    pedestrian_bridge_clearance,
)
from outshine.architecture.transport.rail_ballast import fit_shared_ballast
from outshine.architecture.transport.rail_formation import RailFormation
from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_portals import route_portals
from outshine.architecture.transport.route_tiles import WORLD_CELLS, grid_point
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import Viaduct
from outshine.architecture.transport.water_span import WaterSpan
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.polygons import FootprintIndex
from outshine.geometry.route_sections import route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import (
    at_grade_routes,
    indexed_surface_elevations,
    route_area,
)
from outshine.terrain.lattice import terrain_grid
from outshine.water.water_surface import WaterBody
from outshine.world.mesh import assemble
from outshine.world.region_preparation import fitted_water_crossings
from outshine.world.view import support_height
from shapely.geometry import LineString, Point, Polygon, box


class BridgePassageTest(unittest.TestCase):
    def test_route_topology_is_local_to_each_nonempty_bank_fit(self):
        source = SimpleNamespace(features=[], height=lambda xy: np.zeros(len(xy)))
        deck = WaterCrossing(
            box(-10, -4, 10, 4),
            WaterSpan(np.array([-10, 0]), np.array([1, 0]), 20, 1.5, 0),
            box(-10, -3, 10, 3),
            1,
        )
        vertices, quads = terrain_grid(source, 30)

        def fit(decks):
            return bridge_terrain(
                source, decks, box(-30, -30, 30, 30), box(-6, -30, 6, 30),
                {}, vertices, quads, source.height, (), (),
            )

        package = "outshine.architecture.transport"
        routes = mock.Mock(wraps=bridge_routes)
        with (
            mock.patch(f"{package}.bridge_passages.bridge_routes", routes),
            mock.patch(f"{package}.bridge_junctions.bridge_routes", routes),
        ):
            self.assertEqual(fit([]), ([], [], [], []))
            routes.assert_not_called()
            for count in (1, 2):
                decks, joints, spans, passages = fit([deck])
                self.assertEqual(decks, [deck])
                self.assertFalse(joints or spans or passages)
                self.assertEqual(routes.call_count, count)

    def test_unfitted_footbridge_cannot_float_on_a_river_as_a_terrain_cap(self):
        tags = {"id": 12, "class": "path", "subclass": "footway", "brunnel": "bridge"}
        source = SimpleNamespace(
            features=[("transportation", LineString([(-4, 0), (4, 0)]), tags)],
            height=lambda xy: np.zeros(len(xy)),
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 111000.0),
            datum=0.0,
        )
        water = WaterBody(box(-10, -30, 10, 30), 0)
        world = assemble(source, 30, water_plan=(water,))
        self.assertNotIn("sidewalk", world)
        (rejected,) = world.architecture.rejected_bridge_caps
        self.assertEqual(rejected.source_id, 12)

    def test_scene_recovers_cycleway_and_keeps_an_independent_crossing(self):
        axes = tuple(
            LineString([(a, 0.0), (b, 0.0)])
            for a, b in ((-48.0, -20.0), (-20.0, 38.0), (38.0, 60.0))
        )
        levels = (1, -1, 0)
        roles = ("bridge", "", "")
        features, routes = [], []
        for identifier, axis, level, role in zip(
            range(81, 84), axes, levels, roles, strict=True
        ):
            tags = {
                "id": identifier,
                "class": "path",
                "subclass": "cycleway",
                "surface": "paved",
                "foot": "yes",
                "layer": level,
                "brunnel": role,
            }
            geometry = ("land", level, role, "", False)
            attributes = RouteAttributes(
                "path",
                geometry,
                (1, -1),
                frozenset({"walk", "bicycle"}),
                tuple(tags.items()),
            )
            nodes = tuple(
                RouteNode(grid_point(x / 111000.0, y / 111000.0), geometry)
                for x, y in axis.coords
            )
            routes.append(RoutePath(((14, 8192, 8192), identifier), attributes, nodes))
            features.append(("transportation", axis, tags))
        source = SimpleNamespace(
            features=features,
            transport_graph=RouteGraph(tuple(routes), (), (), (), ()),
            height=lambda xy: np.zeros(len(xy)),
            metric=lambda lon, lat: np.column_stack((lon, lat)) * 111000.0,
        )
        bridge = axes[0]
        outline = route_area(bridge, 2.8)
        deck = Viaduct(
            outline,
            Polygon(),
            1,
            frozenset(),
            Polygon(),
            np.array(bridge.coords[0]),
            np.array([1.0, 0.0]),
            bridge.length,
            2.0,
            0.0,
            walks=((id(bridge), outline.intersection(box(-49, -2, -20.3, 2))),),
            walk_materials=((id(bridge), "sidewalk"),),
            supports=(),
            outline_id=86,
        )

        world = assemble(source, 70, viaducts=(deck,))
        (path,) = world.architecture.fitted_paths
        self.assertTrue(path.columns)
        self.assertEqual(path.route_evidence.toward_ground, {"bicycle", "walk"})
        self.assertEqual(path.carrier.outline_id, 86)
        self.assertGreater(path.carrier.opening.length, 1.79)
        self.assertIn(
            82, {cap.source_id for cap in world.architecture.rejected_bridge_caps}
        )
        axis = np.c_[np.linspace(-24.0, 45.0, 200), np.zeros(200)]
        elevation = indexed_surface_elevations(world["sidewalk"])(axis)
        self.assertTrue(np.isfinite(elevation).all())
        self.assertLessEqual(
            np.max(np.abs(np.diff(elevation) / np.diff(axis[:, 0]))), 0.08001
        )

        source.features.append(
            ("transportation", LineString([(8, -14), (8, 14)]), {"class": "service"})
        )
        blocked = assemble(source, 70, viaducts=(deck,))
        self.assertFalse(blocked.architecture.fitted_paths)
        self.assertTrue(len(blocked.ground_pavement("road")[1]))

    def test_fitted_path_opens_terrain_and_preserves_the_ground_under_its_deck(self):
        terrain = lambda xy: np.clip(xy[:, 0] / 4, -1, 1)
        source = SimpleNamespace(
            height=terrain,
            features=[
                (
                    "transportation",
                    box(2, -3, 6, 3),
                    {"id": 71, "class": "bridge", "brunnel": "bridge", "layer": 1},
                )
            ],
        )
        sampler = SimpleNamespace(
            heights=lambda xy: np.full(len(xy), 0.25),
            end_breaks=lambda *_: np.empty(0),
        )

        def part(start, end):
            line = LineString([(start, 0), (end, 0)])
            station, sections, _, area = route_sections(line, 1.8)
            route = PassageRoute(
                line, station, sections, area, (), np.empty(0), "sidewalk", ()
            )
            return floor_mesh(
                route, np.full(len(station), 0.25), sample_profile(route, sampler)
            )

        raised, ground = part(-8, 0), part(0, 8)
        top = raised.surface.mesh
        deck = close_surface(Mesh(top.vertices, top.triangles[:, ::-1]), 0.2)
        path = FittedPath(ground, raised, deck, (), (), ((71, ground.footprint),))
        world = assemble(source, 16, planned_paths=(path,))
        pavement = indexed_surface_elevations(world["sidewalk"])
        np.testing.assert_allclose(
            pavement([[-4, 0], [-0.01, 0], [0.01, 0], [4, 0]]), 0.25
        )
        ground_height = indexed_surface_elevations(world["ground"])
        self.assertLess(ground_height([[-4, 0]])[0], -0.9)
        self.assertFalse(np.isfinite(ground_height([[4, 0]])[0]))
        self.assertEqual(
            [cap.source_id for cap in world.architecture.rejected_bridge_caps], [71]
        )

    def test_higher_underpass_trial_keeps_last_connected_bridge(self):
        source = SimpleNamespace(
            features=[
                (
                    "transportation",
                    LineString([(a, 0), (b, 0)]),
                    {"class": "secondary", **tags},
                )
                for a, b, tags in (
                    (-30, -10, {}),
                    (-10, 10, {"brunnel": "bridge", "layer": 1}),
                    (10, 30, {}),
                )
            ],
            height=lambda xy: np.zeros(len(xy)),
        )
        deck = WaterCrossing(
            box(-10, -4, 10, 4),
            WaterSpan(np.array([-10, 0]), np.array([1, 0]), 20, 1.5, 0),
            box(-10, -3, 10, 3),
            1,
        )
        line = LineString([(8, -12), (8, 12)])
        station, sections, _, footprint = route_sections(line, 2)
        under = np.flatnonzero(abs(station - 12) <= 4)
        walk = PassageRoute(
            line,
            station,
            sections,
            footprint,
            ((0, under, np.full(len(under), -1.5)),),
            np.zeros(len(station)),
            "sidewalk",
            (),
        )
        vertices, quads = terrain_grid(source, 30)
        raised = SimpleNamespace(
            mesh=Mesh(
                np.array([[5.0, -15, 2], [11, -15, 2], [11, 15, 2], [5, 15, 2]]),
                np.array([[0, 1, 2], [0, 2, 3]]),
            )
        )

        def fit_banks(decks):
            span = decks[0].span
            if 2.9 <= span.elevation <= 3.1:
                return [raised], [span]
            return [], []

        with mock.patch(
            "outshine.architecture.transport.bridge_passages.passage_routes",
            return_value=[walk],
        ):
            decks, junctions, spans, passages = fit_bridge_levels(
                source,
                [deck],
                box(-30, -30, 30, 30),
                box(-5, -30, 5, 30),
                vertices,
                quads,
                source.height,
                (),
                (),
                fit_banks,
            )
        self.assertIs(spans[0], decks[0].span)
        self.assertAlmostEqual(spans[0].elevation, 3)
        self.assertEqual(junctions, [raised])
        self.assertEqual(passages, [])

    def test_passage_preserves_clearance_between_profile_stations(self):
        line = LineString([(0, 0), (48, 0)])
        station, sections, _, footprint = route_sections(line, 2.0)
        middle = (station[len(station) // 2 - 1] + station[len(station) // 2]) / 2
        domain = box(middle - 0.05, -0.8, middle + 0.05, 0.8)
        corners = np.asarray(domain.exterior.coords)[:4]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        ceiling = Mesh(np.c_[corners, [2.42, 2.4, 2.45, 2.46]], faces)
        floor = Mesh(np.c_[corners, np.full(4, -0.5)], faces)
        route = PassageRoute(
            line,
            station,
            sections,
            footprint,
            (),
            np.full(len(station), -np.inf),
            "sidewalk",
            (),
            clearance_floors=((floor, domain, 0.1),),
            clearance_ceilings=((ceiling, domain, 2.7),),
        )
        ground = SimpleNamespace(
            heights=lambda xy: np.zeros(len(xy)),
            end_breaks=lambda *_: np.empty(0),
        )
        sample = sample_profile(route, ground)
        (elevations,), _ = solve_profiles((route,), (sample,), (), ())
        pavement = floor_mesh(route, elevations, sample).surface.mesh
        xy, upper, path = surface_overlay(ceiling, pavement, domain)
        self.assertGreater(len(xy), 0)
        self.assertGreaterEqual(
            min(face_height(ceiling, upper, xy) - face_height(pavement, path, xy)),
            2.7 - 1e-8,
        )

        blocked = replace(route, clearance_floors=((floor, domain, 0.3),))
        self.assertIsNone(solve_profiles((blocked,), (sample,), (), ()))

    def test_passage_matches_measured_cross_sections_at_both_ends(self):
        line = LineString([(0, 0), (40, 0)])
        station, sections, _, footprint = route_sections(line, 2.0)
        route = PassageRoute(
            line,
            station,
            sections,
            footprint,
            (),
            np.full(len(station), -np.inf),
            "sidewalk",
            (),
        )
        ground = SimpleNamespace(heights=lambda xy: np.zeros(len(xy)))
        profiles = (
            LineString([(0, -1, 0.41), (0, 0.3, 0.45), (0, 1, 0.4)]),
            LineString([(40, -1, 0.09), (40, -0.4, 0.12), (40, 1, 0.1)]),
        )
        sample = sample_profile(route, ground, edge_profiles=profiles)
        (elevations,), _ = solve_profiles((route,), (sample,), (), ())
        floor = floor_mesh(route, elevations, sample)
        for profile in profiles:
            xyz = np.asarray(profile.coords)
            np.testing.assert_allclose(
                floor.surface.partition_heights(xyz[:, :2]), xyz[:, 2], atol=1e-8
            )
        truncated = LineString([(40, -1, 0.1), (40, 0, 0.12)])
        with self.assertRaisesRegex(ValueError, "full-width profile"):
            sample_profile(route, ground, edge_profiles=(profiles[0], truncated))

    def test_water_bridge_carries_walks_between_their_mapped_mouths(self):
        origin = WORLD_CELLS // 2
        ground = ("land", 0, "", "", False)
        tags = {
            "class": "path",
            "subclass": "footway",
            "width": "2.4",
            "surface": "paved",
        }

        def project(lon, lat):
            cells = np.array([grid_point(x, y) for x, y in zip(lon, lat, strict=True)])
            return (cells - origin) * [1, -1]

        source = SimpleNamespace(
            features=(),
            metric=project,
            lon=0.0,
            lat=0.0,
            metres=np.ones(2),
        )
        land = box(-40, -40, 40, 40)
        water = box(-14, -40, 12, 40)
        bridge = WaterCrossing(
            box(-20, -5, 20, 5),
            WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 2.0, 0),
            box(-20, -4, 20, 4),
            1,
        )
        floors = ((water, SimpleNamespace(level_at=lambda xy: np.zeros(len(xy)))),)
        args = (source, (bridge,), land, water, floors, Polygon(), ())
        for role, south, north in (("", -22, 24), ("tunnel", -6, 6)):
            with self.subTest(role=role):
                lower = ("land", -1, role, "", False)
                paths = tuple(
                    RoutePath(
                        ((14, 8192, 8192), i),
                        RouteAttributes(
                            "path",
                            level,
                            (1, -1),
                            frozenset({"walk"}),
                            tuple(tags.items()),
                        ),
                        tuple(
                            RouteNode((origin + x, origin - y), level)
                            for x, y in points
                        ),
                    )
                    for i, (level, points) in enumerate(
                        (
                            (ground, [(18, -36), (18, south)]),
                            (lower, [(18, south), (18, 0), (18, north)]),
                            (ground, [(18, north), (18, 36)]),
                        )
                    )
                )
                portals = route_portals(paths)
                self.assertEqual(len(portals), 2)

                source.road_bridge_graph = RouteGraph(paths, (), (), (), portals)
                (route,) = passage_routes(*args)
                self.assertEqual(route.layer, -1)
                self.assertEqual(route.mapped_tunnel, bool(role))
                endpoints = (
                    [(18.0, -36.0), (18.0, 36.0)]
                    if role
                    else [(18.0, south), (18.0, north)]
                )
                self.assertEqual(
                    [route.line.coords[0], route.line.coords[-1]], endpoints
                )
                if role:
                    short_roof = WaterCrossing(
                        box(14, -1, 20, 1), bridge.span, box(14, -1, 20, 1), 1
                    )
                    self.assertEqual(
                        passage_routes(
                            source, (short_roof,), land, water, floors, Polygon(), ()
                        ),
                        [],
                    )
                np.testing.assert_allclose(
                    np.linalg.norm(np.diff(route.sections, axis=1), axis=2)[[0, -1], 0],
                    2.4,
                    atol=1e-6,
                )
                height = lambda xy: np.ones(len(xy))
                vertices, quads = terrain_grid(SimpleNamespace(height=height), 40)
                sample = sample_profile(
                    route, GroundSections(vertices, quads, height, ())
                )
                (profile,), lift = solve_profiles(
                    (route,), (sample,), (bridge,), np.zeros(1)
                )
                fitted = floor_mesh(route, profile, sample)
                np.testing.assert_allclose(
                    fitted.surface.partition_heights(
                        np.asarray(route.line.coords)[[0, -1]]
                    ),
                    1.0,
                )
                _, columns, ceiling = route.ceilings[0]
                self.assertTrue((profile[columns] <= ceiling + lift[0] + 1e-7).all())
                source.road_bridge_graph = RouteGraph(paths, (), (), (), portals[:1])
                self.assertEqual(passage_routes(*args), [])

    def test_split_deck_carriageway_keeps_paint_on_each_fragment(self):
        axis = shapely.MultiLineString([[(0, 0), (24, 0)], [(36, 0), (60, 0)]])
        tags = {"class": "secondary", "lanes": "2", "surface": "asphalt", "oneway": 1}
        paint = network_lane_paint(((axis, tags, 7.0),), box(0, -4, 60, 4))
        self.assertTrue(paint.intersects(box(0, -4, 24, 4)))
        self.assertTrue(paint.intersects(box(36, -4, 60, 4)))
        self.assertFalse(paint.intersects(box(25, -4, 35, 4)))

    def test_bidirectional_deck_marks_two_lanes_where_they_fit(self):
        axis = LineString([(0, 0), (60, 0)])
        tags = {"class": "secondary", "surface": "asphalt"}
        footprint = box(0, -3.25, 60, 3.25)
        paint = network_lane_paint(((axis, tags, 6.5),), footprint)
        self.assertTrue(paint.covers(shapely.Point(1.5, 0)))
        self.assertFalse(paint.covers(shapely.Point(4.5, 0)))
        for rules, width in (
            (tags, 5.0),
            (tags | {"lanes": "1"}, 6.5),
            (tags | {"lane_markings": "no"}, 6.5),
            (tags | {"class": "minor"}, 6.5),
        ):
            self.assertIsNone(network_lane_paint(((axis, rules, width),), footprint))

    def test_shallow_branch_keeps_edge_paint_out_of_the_shared_carriageway(self):
        through = LineString([(0, 0), (70, 0)])
        branch = LineString([(10, 0), (60, 9)])
        tags = {"class": "secondary", "surface": "asphalt"}
        pavement = shapely.union_all(
            [axis.buffer(3.5, cap_style="flat") for axis in (through, branch)]
        )
        paint = network_lane_paint(
            ((through, tags, 7), (branch, tags, 7)), pavement, edge_lines=True
        )
        self.assertTrue(paint.covers(shapely.Point(20, -3.3)))
        self.assertFalse(paint.intersects(box(19, 3.24, 21, 3.36)))
        self.assertTrue(paint.covers(shapely.Point(64, 3.3)))
        window = box(18, -3.5, 28, 3.5)
        cropped = network_lane_paint(
            ((through, tags, 7), (branch, tags, 7)),
            pavement.intersection(window),
            edge_lines=True,
        )
        self.assertAlmostEqual(
            cropped.symmetric_difference(paint.intersection(window)).area, 0
        )

    def test_navigation_fit_uses_the_full_opening_across_water_crops(self):
        river = box(-65, -75, 65, 75)
        body = WaterBody(river, 0.5)
        channel = box(-10, -75, 10, 75)
        hull = box(-81, -4, 81, 4)
        span = WaterSpan(
            np.array([-81.0, 0.0]), np.array([1.0, 0.0]), 162.0, 10.0, 0.03
        )
        deck = WaterCrossing(hull, span, hull, 2, navigation=(channel, 12.0))
        source = SimpleNamespace(
            features=[], lat=0, lon=0, datum=0, metres=np.full(2, 111000.0)
        )
        [full] = fit_water_clearance(source, (deck,), [(river, body)])
        [crop] = fit_water_clearance(
            source, (deck,), [(river.intersection(box(2, -60, 15, 60)), body)]
        )
        points = np.array([[-10.0, 0.0], [10.0, 0.0]])
        np.testing.assert_allclose(
            crop.span.height(points), full.span.height(points), rtol=0, atol=1e-8
        )
        soffit = full.span.height(points) - full.thickness
        self.assertGreaterEqual(
            (soffit - body.heights(source, points)).min(), 12 - 2e-6
        )

    def test_curved_cycleway_uses_the_generated_profile_length(self):
        domain = box(-100, -100, 100, 100)
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 100)
        ground = GroundSections(vertices, quads, terrain, ())
        line = LineString([(0, 0), (9, 0), (43, 17), (63, 17)])
        edge = np.array([[0, -1], [0, 1]])
        outline = box(-10, -2, 0, 2)
        span = WaterSpan(np.array([-10, 0]), np.array([1, 0]), 10.0, 0.0, 0.0)
        crossing = WaterCrossing(outline, span, outline, 1)

        approach = fit_cycleway(line, edge, crossing, ground, domain, outline, 2, 26)

        self.assertIsNotNone(approach)
        self.assertTrue(approach.joined_edge.equals(LineString(edge)))

        first = box(2, -0.5, 2.002, -0.497)
        second = box(3, -0.5, 3.002, -0.497)
        distant = (box(40 + i * 2, -28, 41 + i * 2, -24) for i in range(32))
        duplicate = FootprintIndex((outline, first, first, *distant))
        unblocked = fit_cycleway(
            line, edge, crossing, ground, domain, duplicate.occupied, 2, 26
        )
        self.assertTrue(unblocked.footprint.equals(approach.footprint))
        blocked = FootprintIndex((outline, first, second))
        self.assertIsNone(
            fit_cycleway(line, edge, crossing, ground, domain, blocked.occupied, 2, 26)
        )

    def test_cycleway_landing_replaces_only_the_carried_length_of_its_source(self):
        domain = box(-80, -80, 80, 80)
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 80)
        ground = GroundSections(vertices, quads, terrain, ())
        outline = box(-10, -2, 0, 2)
        span = WaterSpan(np.array([-10, 0]), np.array([1, 0]), 10.0, 0.5, 0.0)
        deck = WaterCrossing(outline, span, outline, 1, pedestrian_paving=outline)
        tags = {"class": "path", "subclass": "cycleway", "width": "2.6", "id": 17}
        approach = LineString([(0, 0), (23, 0), (62, 4)])
        features = (
            (
                "transportation",
                LineString([(-10, 0), (0, 0)]),
                tags | {"brunnel": "bridge", "layer": 1, "id": 11},
            ),
            ("transportation", approach, tags),
            (
                "transportation",
                box(2, 0.8, 4, 2),
                {"class": "path", "subclass": "footway", "surface": "sett", "id": 19},
            ),
            (
                "transportation",
                LineString([(6, -4), (6, 4)]),
                {"class": "path", "subclass": "footway", "id": 20},
            ),
        )
        [landing] = cycleway_approaches(
            features, (deck,), lambda: ground, domain, Polygon(), (), water=Polygon()
        )
        paved = at_grade_routes(
            [
                *((geom, props) for _, geom, props in features),
                (
                    approach,
                    {**tags, "id": 18, "seam_source_ids": (18, 17)},
                ),
            ],
            domain,
            carried_routes=(landing.replacement,),
        )
        self.assertEqual(landing.replacement.source, 17)
        self.assertAlmostEqual(landing.path.joined_edge.length, 2.6)
        self.assertAlmostEqual(
            landing.replacement.axis.length, landing.path.route.line.length
        )
        self.assertFalse(paved["sidewalk"].covers(Point(3, 0)))
        self.assertTrue(paved["sidewalk"].covers(Point(6, 0)))
        self.assertTrue(paved["sidewalk"].covers(Point(56, 3.5)))
        self.assertTrue(paved["paving"].covers(Point(3, 1.2)))

    def test_bridge_clearance_keeps_ground_footway_entrances_connected(self):
        domain = box(-30, -30, 30, 30)
        ground = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=ground), 30)
        area = box(-9, -3, 9, 3)
        tags = {"class": "path", "subclass": "footway", "width": "1.8", "id": 1}
        features = (
            (area, tags),
            (LineString([(-20, 0), (-7, 0)]), tags | {"id": 2, "width": "3"}),
            (LineString([(7, 0), (20, 0)]), tags | {"id": 3}),
        )

        def cuts(footprint, top_z):
            mesh = patch_mesh(
                footprint, lambda xy: np.full(len(xy), top_z), np.zeros(2), 2.0
            )
            deck = SimpleNamespace(
                footprint=footprint, top=mesh, ground_replacements=()
            )
            return pedestrian_bridge_clearance(
                features, (deck,), vertices, quads, domain
            )

        shoulder = box(-5, 1, 5, 6)
        trimmed = at_grade_routes(features, domain, walk_cuts=cuts(shoulder, 2.0))
        sidewalk = trimmed["sidewalk"]
        self.assertAlmostEqual(sidewalk.intersection(shoulder).area, 0.0)
        self.assertTrue(sidewalk.covers(LineString([(-19, 0), (19, 0)])))
        self.assertFalse(cuts(shoulder, 5.0))
        self.assertFalse(cuts(box(-1, -4, 1, 4), 2.0))
        self.assertFalse(cuts(box(-13, 1.5, -10, 2.0), 2.0))

        over_entry = box(-13, 1, -10, 2)
        self.assertFalse(area.intersects(over_entry))
        entry_cut = cuts(over_entry, 2.0)
        self.assertEqual([key[0] for key in entry_cut], [2])
        at_entry = at_grade_routes(features, domain, walk_cuts=entry_cut)["sidewalk"]
        self.assertAlmostEqual(at_entry.intersection(over_entry).area, 0.0)
        self.assertTrue(at_entry.covers(LineString([(-19, 0), (19, 0)])))
        self.assertFalse(cuts(box(-13, -2, -10, 2), 2.0))

    def test_refined_bank_preserves_its_interfaces_and_samples_the_cut(self):
        footprint = box(0, 0, 4, 4)
        contact = LineString([(0, 0), (0, 4)])
        pavement = SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy)))
        bank = BankSlope(
            footprint,
            contact,
            footprint.boundary.difference(contact),
            contact.boundary,
            SimpleNamespace(surface=pavement),
        )
        ground = np.array([[0, 0, 1], [4, 0, 1], [4, 4, 1], [0, 4, 1]], dtype=float)
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        mesh = refine_bank_surface(bank, ground, faces)
        probes = np.array([[0, 2, 1], [1, 1, 1], [2, 2, 1], [3, 3, 1]])
        boundary = shapely.intersects_xy(footprint.boundary, *mesh.vertices[:, :2].T)
        self.assertEqual(
            set(map(tuple, mesh.vertices[boundary])), set(map(tuple, ground))
        )
        self.assertGreater(len(mesh.triangles), len(faces))
        sample = SurfaceSampler(mesh).partition_heights(probes[1:, :2])
        np.testing.assert_allclose(sample, bank.heights(probes[1:]), atol=0.02)

    def test_dry_approach_cuts_open_ground_and_reserves_the_road(self):
        domain = box(-20, -20, 20, 20)
        terrain = lambda xy: np.ones(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 20)
        ground = GroundSections(vertices, quads, terrain, ())
        line = LineString([(-8, 0), (8, 0)])
        station, sections, _, footprint = route_sections(line, 2)
        route = PassageRoute(
            line, station, sections, footprint, (), np.empty(0), "paving", ()
        )
        path = floor_mesh(route, np.zeros(len(station)), sample_profile(route, ground))
        road = box(-20, -20, 20, -1)
        (bank,) = approach_banks([path], ground, footprint.union(road), domain)
        self.assertLessEqual(bank.footprint.intersection(road).area, 1e-6)
        np.testing.assert_allclose(
            bank_rim(np.array([[0, 1, 1], [0, -1, 1]]), [bank]), [0, 1], atol=3e-6
        )
        toe = np.asarray([[0, bank.footprint.bounds[3], 1]])
        np.testing.assert_allclose(bank.heights(toe), [1], atol=3e-6)
        triangles = bank.surface.mesh.vertices[bank.surface.mesh.triangles]
        normals = np.cross(
            triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
        )
        self.assertLessEqual(
            np.linalg.norm(normals[:, :2] / normals[:, 2, None], axis=1).max(), 0.750001
        )

        edge_view = box(-20, -20, 20, 2.75)
        barriers = footprint.union(road)
        [clipped] = approach_banks([path], ground, barriers, edge_view)
        self.assertLessEqual(clipped.footprint.bounds[3], edge_view.bounds[3])
        beyond_view = box(-20, 2.8, 20, 2.9)
        self.assertFalse(
            list(approach_banks([path], ground, barriers.union(beyond_view), edge_view))
        )

    def test_excavated_bank_continues_to_a_masonry_abutment(self):
        domain = box(-20, -20, 20, 20)
        terrain = lambda xy: np.ones(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 20)
        ground = GroundSections(vertices, quads, terrain, ())
        line = LineString([(-8, 0), (8, 0)])
        station, sections, _, footprint = route_sections(line, 2)
        route = PassageRoute(
            line, station, sections, footprint, (), np.empty(0), "paving", ()
        )
        path = floor_mesh(route, np.zeros(len(station)), sample_profile(route, ground))
        masonry = box(-15, -6, -8, 6)
        road = box(-20, -20, 20, -1)
        occupied = shapely.union_all([masonry, road, footprint])
        (bank,) = approach_banks(
            [path],
            ground,
            occupied,
            domain,
            allow_fill=True,
            abutments=LineString([(-8, -6), (-8, 6)]),
        )
        self.assertLessEqual(bank.footprint.intersection(occupied).area, 1e-6)
        points = np.array([[-8, 1, 1], [-8, 2, 1], [-8, 3, 1], [8, 1, 1]])
        z = bank.heights(points)
        np.testing.assert_allclose(z[[0, 2, 3]], [0, 1, 1], atol=3e-6)
        self.assertGreater(z[1], 0.05)
        self.assertLess(z[1], 0.95)

    def test_fitted_channel_adds_missing_span_once_and_skips_pending_culverts(self):
        domain = box(-60, -60, 60, 60)
        canal = WaterBody(box(-4, -60, 4, 60), 0.0, water_class="canal")
        source = SimpleNamespace(
            features=[
                (
                    "transportation",
                    LineString([(a, 0), (b, 0)]),
                    {"class": "primary"} | ({"brunnel": "bridge"} if a == -6 else {}),
                )
                for a, b in ((-60, -6), (-6, 6), (6, 60))
            ],
            covered_height=lambda xy: np.zeros(len(xy)),
            water_bridge_profiles={},
        )
        (road,) = fitted_water_crossings(source, domain, [canal], ())
        self.assertTrue(road.inferred_carriageway)
        self.assertFalse(list(fitted_water_crossings(source, domain, [canal], [road])))
        pending = replace(canal, pending_culvert=True)
        self.assertFalse(list(fitted_water_crossings(source, domain, [pending], ())))

    def test_short_footbridge_uses_unique_dry_approaches_beside_a_road(self):
        domain = box(-90, -90, 90, 90)
        river = box(-23, -90, 20, 90)
        bridge = {"brunnel": "bridge", "layer": 1}
        path = {"class": "path", "subclass": "footway", "surface": "paved"}
        road = {"class": "secondary"}
        features = [
            ("transportation", LineString([(x, y) for x in xs]), tags)
            for y, xs, tags in (
                (0, (-80, -40), road),
                (0, (-40, 40), road | bridge),
                (0, (40, 80), road),
                (6, (-80, -35, -10), path),
                (6, (-10, 8), path | bridge),
                (6, (8, 34, 80), path),
            )
        ]

        def plan(rows):
            return list(
                plan_water_crossings(rows, domain, river, lambda xy: np.zeros(len(xy)))
            )

        carriageway, walk = plan(features)
        self.assertTrue(carriageway.inferred_carriageway)
        self.assertTrue(walk.requires_bank_fit)
        self.assertTrue(walk.footprint.covers(LineString([(-35, 6), (34, 6)])))
        self.assertIn((-35, 6), walk.footprint.exterior.coords)
        self.assertIn((34, 6), walk.footprint.exterior.coords)
        self.assertEqual(walk.walk_surfaces[0][0], "sidewalk")
        branch = ("transportation", LineString([(8, 6), (36, 10), (70, 10)]), path)
        private = (*features[-1][:2], path | {"access": "private"})
        for rows in (features + [branch], [*features[:-1], private]):
            (only_road,) = plan(rows)
            self.assertTrue(only_road.inferred_carriageway)
        self.assertFalse(plan(features[3:]))

    def test_cropped_bridge_still_reaches_the_dry_approach(self):
        water = box(-4, -40, 5, 40)
        crop = box(-2, -12, 12, 12)
        for tags in ({"class": "path", "subclass": "footway"}, {"class": "primary"}):
            with self.subTest(tags=tags):
                features = [
                    ("transportation", LineString([(a, 0), (b, 0)]), tags | extra)
                    for a, b, extra in (
                        (-40, -6, {}),
                        (-6, 4, {"brunnel": "bridge", "layer": 1}),
                        (4, 6, {}),
                        (6, 40, {}),
                    )
                ]

                def plan(domain, height=lambda xy: np.zeros(len(xy)), rows=features):
                    return list(plan_water_crossings(rows, domain, water, height))

                (whole,) = plan(box(-40, -40, 40, 40))
                (visible,) = plan(crop)
                self.assertTrue(whole.footprint.equals(visible.footprint))
                self.assertTrue(visible.footprint.covers(LineString([(4, 0), (5, 0)])))
                self.assertFalse(plan(box(10, -12, 20, 12)))
                self.assertFalse(
                    plan(crop, lambda xy: np.where(xy[:, 0] < -2, np.nan, 0))
                )

    def test_discarded_terrain_border_cannot_break_a_bank_connection(self):
        water = box(-4, -40, 4, 40)
        routes = [
            (LineString([(a, 0), (b, 0)]), {"class": "primary"} | tags)
            for a, b, tags in (
                (-40, -6, {}),
                (-6, 6, {"brunnel": "bridge", "layer": 1}),
                (6, 40, {}),
            )
        ]
        features = [("transportation", g, tags) for g, tags in routes]

        def height(xy):
            return np.where(xy[:, 0] > 25, 0.4 * np.clip(xy[:, 1], -2, 2), 0.0)

        source = SimpleNamespace(features=features, height=height)
        source.road_terrain = SimpleNamespace(grid=lambda r: terrain_grid(source, r))
        # Crop either the deck shoulder or just the approach beyond it.
        for radius in (12, 32):
            with self.subTest(radius=radius):
                crop = box(-radius, -radius, radius, radius)
                vertices, _ = terrain_grid(source, radius)
                decks = list(plan_water_crossings(features, crop, water, height))
                self.assertEqual(len(decks), 1)
                fit = bridge_bank_fitter(
                    source,
                    decks,
                    crop,
                    water,
                    at_grade_routes(routes, crop),
                    vertices,
                    height,
                )
                patches, joined = fit(decks)
                self.assertEqual(len(joined), 1)
                self.assertEqual(len(patches), 2)
                for patch in patches:
                    x = 6 if patch.footprint.centroid.x > 0 else -6
                    points = np.array([[x, -1], [x, 0], [x, 1]])
                    sample = indexed_surface_elevations(
                        (patch.mesh.vertices, patch.mesh.triangles)
                    )
                    np.testing.assert_allclose(
                        sample(points), joined[0].height(points), atol=1e-6
                    )

    def test_adjacent_canal_bridges_share_a_feasible_bank_without_lowering_either(self):
        domain = box(-60, -60, 60, 60)
        water = box(-4, -60, 4, 60)
        routes = []
        for y, tags in (
            (0, {"class": "primary"}),
            (5.5, {"class": "path", "subclass": "footway"}),
        ):
            for a, b in ((-60, -6), (-6, 6), (6, 60)):
                span = {"brunnel": "bridge", "layer": 1} if a == -6 else {}
                routes.append((LineString([(a, y), (b, y)]), tags | span))
        features = [("transportation", g, tags) for g, tags in routes]
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        vertices, _ = terrain_grid(source, 60)
        road, walk = plan_water_crossings(features, domain, water, source.height)
        road = replace(road, span=replace(road.span, elevation=0.32))
        decks = [road, walk]
        fit = bridge_bank_fitter(
            source,
            decks,
            domain,
            water,
            at_grade_routes(routes, domain),
            vertices,
            source.height,
        )
        patches, joined = fit(decks)
        self.assertFalse(joined)
        revised, banks, joined = _retry_parallel_banks(decks, patches, joined, fit)
        self.assertEqual(len(joined), 2)
        self.assertIs(revised[0], road)
        self.assertGreater(revised[1].span.elevation, walk.span.elevation)
        self.assertEqual(revised[1].span.grade, walk.span.grade)
        self.assertEqual(len(banks), 2)

    def test_higher_parallel_walk_can_meet_both_banks_only_after_clearance_check(self):
        span = WaterSpan(np.zeros(2), np.array([1, 0]), 30, 0, 0.01)
        area = box(0, -3, 30, 3)
        road = WaterCrossing(area, span, area, 1, inferred_carriageway=True)
        path = box(0, 4, 30, 6)
        walk = WaterCrossing(
            path,
            WaterSpan(np.array([30, 5]), np.array([-1, 0]), 30, 0.9, -0.005),
            Polygon(),
            1,
            walk_surfaces=(("sidewalk", path),),
        )
        decks = [road, walk]

        def clearance(deck):
            self.assertAlmostEqual(deck.span.elevation, 0.3)
            self.assertAlmostEqual(deck.span.grade, -0.01)
            return replace(deck, span=replace(deck.span, elevation=0.34))

        def fit(trial):
            self.assertIs(trial[0], road)
            self.assertAlmostEqual(trial[1].span.elevation, 0.34)
            return [], [deck.span for deck in trial]

        kept, _, joined = _retry_parallel_banks(decks, [], [], fit)
        self.assertIs(kept, decks)
        self.assertFalse(joined)
        revised, _, joined = _retry_parallel_banks(
            decks, [], [], fit, clearance=clearance
        )
        self.assertEqual(len(joined), 2)
        self.assertIs(revised[1].span, joined[1])

    def test_opposing_walk_grade_rechecks_clearance_before_bank_fit(self):
        road_span = WaterSpan(np.zeros(2), np.array([1, 0]), 30, 1, 0.02)
        area = box(0, -3, 30, 3)
        road = WaterCrossing(area, road_span, area, 1, inferred_carriageway=True)
        path = box(0, 4, 30, 6)
        walk = WaterCrossing(
            path,
            WaterSpan(np.array([30, 5]), np.array([-1, 0]), 30, 1, 0.02),
            Polygon(),
            1,
            walk_surfaces=(("sidewalk", path),),
        )

        def clearance(deck):
            self.assertAlmostEqual(deck.span.elevation, 1.6)
            self.assertAlmostEqual(deck.span.grade, -0.02)
            return replace(deck, span=replace(deck.span, elevation=1.7))

        def fit(decks):
            self.assertAlmostEqual(decks[1].span.elevation, 1.7)
            return [], [deck.span for deck in decks]

        decks, _, joined = _retry_parallel_banks(
            [road, walk], [], [], fit, clearance=clearance
        )
        self.assertEqual(len(joined), 2)
        self.assertIs(decks[1].span, joined[1])

    def test_failed_road_recovery_never_trades_away_a_connected_walk(self):
        span = WaterSpan(np.zeros(2), np.array([1, 0]), 10, 0.4, 0)
        area = box(0, -3, 10, 3)
        road = WaterCrossing(area, span, area, 1, inferred_carriageway=True)
        path = box(0, 4, 10, 6)
        walk = WaterCrossing(
            path,
            replace(span, origin=np.array([0, 5]), elevation=0),
            Polygon(),
            1,
            walk_surfaces=(("sidewalk", path),),
        )
        decks = [road, walk]

        def loses_walk(trial):
            self.assertGreater(trial[1].span.elevation, 0)
            return [], [trial[0].span]

        kept, _, joined = _retry_parallel_banks(decks, [], [walk.span], loses_walk)
        self.assertIs(kept, decks)
        self.assertIs(joined[0], walk.span)

    def test_road_bank_follows_supported_pavement_and_leaves_bridge_open(self):
        domain = box(-24, -12, 24, 12)
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 24)
        ground = GroundSections(vertices, quads, terrain, ())
        footprint = box(-16, -2, 16, 2)
        top = patch_mesh(footprint, lambda xy: np.full(len(xy), 1.0), np.zeros(2), 1)
        road = SimpleNamespace(
            top=top,
            footprint=footprint,
            ground_pavement=box(-16, -2, 0, 2),
            pavement_contacts=(LineString([(-16, -2), (-16, 2)]),),
            ground_seams=(),
        )
        contact = RoadBankContact.from_network(road)
        retained_route = box(-20, -5, 20, -2.2)
        [bank] = road_approach_banks((contact,), ground, retained_route, domain)

        self.assertTrue(bank.footprint.disjoint(retained_route))
        self.assertLessEqual(bank.footprint.bounds[2], 2e-6)
        self.assertGreater(bank.footprint.bounds[0], -16.01)
        probes = np.array([[-8.0, 2.0, 0.0], [-8.0, bank.footprint.bounds[3], 0.0]])
        np.testing.assert_allclose(bank.heights(probes), [1.0, 0.0], atol=3e-6)
        mesh = bank.surface.mesh
        a, b, c = mesh.vertices[mesh.triangles].transpose(1, 0, 2)
        normal = np.cross(b - a, c - a)
        self.assertLessEqual(
            max(np.linalg.norm(normal[:, :2], axis=1) / abs(normal[:, 2])),
            APPROACH_BANK_GRADE + 1e-6,
        )

    def test_raised_rail_bank_fills_open_ground_and_leaves_roadside_retained(self):
        domain = box(-20, -20, 20, 20)
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 20)
        ground = GroundSections(vertices, quads, terrain, ())
        footprint = box(-10, -1, 10, 1)
        height = 2.0
        mesh = Mesh(
            np.c_[np.array(footprint.exterior.coords[:4]), np.full(4, height)],
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        rail = RailFormation(
            footprint,
            np.array([[-10, 0], [10, 0]]),
            SurfaceSampler(mesh),
            open_ends=(
                LineString([(-10, -1), (-10, 1)]),
                LineString([(10, -1), (10, 1)]),
            ),
        )
        road = box(-20, -20, 20, -2)
        [bank] = approach_banks(
            [rail], ground, footprint.union(road), domain, rail=True
        )
        self.assertTrue(bank.footprint.disjoint(road))
        np.testing.assert_allclose(
            bank_rim(np.array([[0, 1, 0], [0, -1, 0]]), [bank]), [height, 0], atol=3e-6
        )
        toe = np.asarray([[0, bank.footprint.bounds[3], 0]])
        np.testing.assert_allclose(bank.heights(toe), [0], atol=3e-6)

    def test_rail_bank_fills_a_free_pocket_and_keeps_an_occupied_route_clear(self):
        domain = box(-24, -24, 24, 24)
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 24)
        ground = GroundSections(vertices, quads, terrain, ())
        footprint = Polygon(
            [(-6, -4), (16, -4), (16, -2), (0, 0), (16, 2), (16, 4), (-6, 4)]
        )
        axes = tuple(LineString([(-6, 0), (0, 0), (16, y)]) for y in (-3, 3))
        mesh = patch_mesh(footprint, lambda xy: np.full(len(xy), 2.0), np.zeros(2), 1)
        rail = RailFormation(
            footprint,
            np.asarray(axes[0].coords),
            SurfaceSampler(mesh, xy_tolerance_m=4e-6, height_tolerance_m=4e-6),
            running_axes=axes,
        )
        probe = Point(3, 0)
        banks = tuple(approach_banks([rail], ground, footprint, domain, rail=True))
        [pocket] = [bank for bank in banks if bank.footprint.covers(probe)]
        self.assertGreater(pocket.heights(np.array([[3, 0, 0]]))[0], 1.9)
        self.assertLessEqual(pocket.footprint.intersection(footprint).area, 1e-6)
        mesh = pocket.surface.mesh
        u, v, w = mesh.vertices[mesh.triangles].transpose(1, 0, 2)
        normal = np.cross(v - u, w - u)
        grade = np.linalg.norm(normal[:, :2], axis=1) / abs(normal[:, 2])
        self.assertLessEqual(max(grade), APPROACH_BANK_GRADE + 1e-6)
        road = box(2, -0.45, 18, 0.45)
        occupied = footprint.union(road)
        banks = approach_banks([rail], ground, occupied, domain, rail=True)
        self.assertTrue(all(bank.footprint.disjoint(road) for bank in banks))

    def test_parallel_beds_share_free_ground_but_preserve_the_service_lane(self):
        domain = box(-24, -24, 24, 24)
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 24)
        ground = GroundSections(vertices, quads, terrain, ())
        rails = []
        for y, z in [(-3, 1.8), (3, 2.2)]:
            footprint = box(-18, y - 1, 18, y + 1)
            mesh = Mesh(
                np.c_[np.array(footprint.exterior.coords[:4]), np.full(4, z)],
                np.array([[0, 1, 2], [0, 2, 3]]),
            )
            rails.append(
                RailFormation(
                    footprint, np.array([[-18, y], [18, y]]), SurfaceSampler(mesh)
                )
            )
        protected = rails[0].footprint.union(rails[1].footprint)
        probes = np.array([[0, -2, 0], [0, 0, 0], [0, 2, 0]])
        for order in (rails, rails[::-1]):
            banks = approach_banks(order, ground, protected, domain, rail=True)
            [shared] = [bank for bank in banks if bank.footprint.covers(Point(0, 0))]
            self.assertTrue(all(shared.borders(rail) for rail in rails))
            np.testing.assert_allclose(shared.heights(probes), [1.8, 2, 2.2], atol=0.01)
        lane = box(-24, -1, 24, 1)
        banks = approach_banks(rails, ground, protected.union(lane), domain, rail=True)
        self.assertTrue(
            all(bank.footprint.intersection(lane).area == 0 for bank in banks)
        )

    def test_enclosed_rail_bank_follows_the_surrounding_bed(self):
        ground_height = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=ground_height), 12)
        ground = GroundSections(vertices, quads, ground_height, ())
        pocket = box(-5, -2.25, 5, 2.25)
        footprint = box(-8, -6, 8, 6).difference(pocket)
        axes = tuple(LineString([(-7, y), (7, y)]) for y in (-4, 4))
        height = lambda xy: 2 + 0.02 * xy[:, 0] + 0.03 * xy[:, 1]
        mesh = patch_mesh(footprint, height, np.zeros(2), 1)
        rail = RailFormation(
            footprint,
            np.asarray(axes[0].coords),
            SurfaceSampler(mesh, xy_tolerance_m=4e-6, height_tolerance_m=4e-6),
            running_axes=axes,
        )
        banks = approach_banks(
            [rail], ground, footprint, box(-12, -12, 12, 12), rail=True
        )
        [pocket_bank] = [bank for bank in banks if bank.footprint.covers(Point(0, 0))]
        self.assertTrue(pocket_bank.exterior.is_empty)
        probes = np.array([[-3, -1, 0], [0, 0, 0], [3, 1, 0]])
        np.testing.assert_allclose(
            pocket_bank.heights(probes), height(probes), atol=0.02
        )

    def test_shared_rail_bed_limits_grade_at_the_ballast_shoulder(self):
        axis = LineString([(-14, 0.4), (14, 0.4)])
        outline = axis.buffer(BALLAST_WIDTH / 2, cap_style="flat")

        def terrain(xy):
            return 0.6 * np.clip((xy[:, 1] - 1.78) / 0.25, 0, 1)

        bed, _ = fit_shared_ballast(outline, (axis,), terrain, ())
        a, b, c = bed.vertices[bed.triangles].transpose(1, 0, 2)
        normal = np.cross(b - a, c - a)
        crossfall = abs(normal[:, 1] / normal[:, 2])
        self.assertLessEqual(crossfall.max(), MAXIMUM_RAIL_GRADE + 1e-6)

    def test_surface_rail_crossing_a_hollow_terraces_the_open_side(self):
        source = SimpleNamespace(
            height=lambda xy: -2.0 * np.exp(-0.5 * (xy[:, 0] / 4.0) ** 2),
            features=[
                (
                    "transportation",
                    LineString([(-40, 0), (40, 0)]),
                    {"class": "rail", "subclass": "rail"},
                ),
                (
                    "transportation",
                    LineString([(-40, -5), (40, -5)]),
                    {"class": "service"},
                ),
            ],
        )
        world = assemble(source, 45)
        bank = indexed_surface_elevations(world["ground"])
        z = bank([[0, 2], [0, 3], [0, 4], [0, 6], [0, -2]])
        self.assertTrue((np.diff(z[:4]) < 0).all())
        self.assertGreater(z[2], -1.5)
        np.testing.assert_allclose(z[-2:], -2.0)
        np.testing.assert_allclose(support_height(world["road"], (0, -5)), -2.0)
        self.assertGreater(support_height(world["rail ballast"], (0, 0)).min(), -0.2)

    def test_bank_breaks_preserve_contact_order_and_fixed_precision(self):
        footprint = box(0, 0, 10, 10).difference(box(3, 3, 5, 5))
        lines = shapely.linestrings([
            [(-1, 4), (11, 4)], [(0, 0), (10, 0)], [(2, 8), (4, 8)],
            [(-1, -1), (0, 0)], [(3.5, 4), (4.5, 4)],
            *[[(i, -1), (i, 11)] for i in range(20, 160)],
        ])
        for grid in (0., .5):
            area = shapely.set_precision(footprint, grid)
            edges = shapely.set_precision(lines, grid)
            parts = shapely.get_parts(shapely.intersection(edges, area))
            expected = parts[(shapely.get_type_id(parts) == 1) & ~shapely.is_empty(parts)]
            with mock.patch.object(shapely, "intersection", wraps=shapely.intersection) as clip:
                actual = _bank_breaks(edges, area)
            self.assertEqual(len(clip.call_args.args[0]), len(edges) if grid else 4)
            np.testing.assert_array_equal(actual[~shapely.is_empty(actual)], expected)

    def test_rail_bank_preserves_the_toe_when_the_full_rise_is_infeasible(self):
        terrain = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 20)
        ground = GroundSections(vertices, quads, terrain, ())
        formation = box(-10, -1, 10, 1)
        mesh = Mesh(
            np.c_[np.asarray(formation.exterior.coords[:4]), np.full(4, 2.0)],
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        rail = RailFormation(
            formation, np.array([[-10, 0], [10, 0]]), SurfaceSampler(mesh)
        )
        bank = fit_approach_bank(
            rail,
            ground,
            box(-10, 1, 10, 2.5),
            LineString([(-10, 1), (10, 1)]),
            allow_fill=True,
        )
        self.assertIsNotNone(bank)
        rim, toe = bank.surface.partition_heights([[0, 1], [0, 2.5]])
        self.assertGreater(rim, 0.9)
        self.assertLessEqual(rim, 1.5 * 0.75 + 1e-6)
        self.assertAlmostEqual(toe, 0.0, places=6)

    def test_soffit_recess_opens_both_faces_of_an_oblique_deck(self):
        polygon = Polygon(
            [(4.3, -245.44), (-6.3, 197.62), (20.74, 198.15), (31.34, -244.91)]
        )
        recess = box(-12, 189.64, 25, 191.88)
        portal = box(recess.bounds[0], 189.9, recess.bounds[2], 191.6)
        meshes = MeshBuffers()
        slab(
            meshes,
            "bridge deck",
            polygon,
            lambda xy: np.full(len(xy), 5.0),
            3.2,
            recess=recess,
        )
        vertices, faces = meshes["bridge deck"]
        triangles = np.asarray(vertices)[faces]
        sides = (
            np.abs(
                np.cross(
                    triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
                )[:, 2]
            )
            < 1e-9
        )
        below_soffit = triangles[:, :, 2].min(axis=1) < 4.6 - 1e-9
        walls = shapely.convex_hull(
            shapely.polygons(triangles[sides & below_soffit, :, :2])
        )
        self.assertFalse(shapely.intersects(walls, portal).any())

    def test_closed_slab_points_outward_with_reversed_rings(self):
        polygon = Polygon(
            [(0, 0), (0, 8), (8, 8), (8, 0)],
            holes=[[(2, 2), (6, 2), (6, 6), (2, 6)]],
        )
        meshes = MeshBuffers()
        slab(meshes, "bridge deck", polygon, lambda xy: 5 + 0.03 * xy[:, 0], 1)
        vertices, faces = meshes["bridge deck"]
        triangles = np.asarray(vertices)[faces]
        normals = np.cross(
            triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
        )
        sides = abs(normals[:, 2]) < 1e-8
        self.assertEqual(np.count_nonzero(sides), 16)
        for centre, normal in zip(
            triangles[sides].mean(axis=1), normals[sides], strict=True
        ):
            outward = 0.01 * normal[:2] / np.linalg.norm(normal[:2])
            self.assertTrue(polygon.contains(Point(centre[:2] - outward)))
            self.assertFalse(polygon.covers(Point(centre[:2] + outward)))

    def test_bank_grading_protects_an_unpaved_path_beside_the_opening(self):
        extent = box(-10, -10, 10, 10)
        opening = box(-1, -1, 1, 1)
        path = LineString([(0, 0), (5, 0)])
        tags = {"class": "path", "surface": "compacted"}
        source = SimpleNamespace(features=[("transportation", path, tags)])
        roads = at_grade_routes([(path, tags)], extent)

        protected = bank_protection(source, extent, Polygon(), opening, roads, [], [])

        self.assertTrue(protected.covers(Point(3, 0)))
        self.assertFalse(protected.covers(Point(0, 0)))

    def test_partitioned_floors_resolve_close_cut_edges(self):
        xs = np.array([0.0, 1.0, 1.0000015, 2.0])
        xy = np.stack(np.meshgrid(xs, [0.0, 1.0]), axis=-1).reshape(-1, 2)
        triangles = (np.arange(3)[:, None] + [0, 1, 5, 0, 5, 4]).reshape(-1, 3)
        mesh = Mesh(np.c_[xy, 0.02 * xy[:, 0]], triangles)
        sampler = SurfaceSampler(mesh, xy_tolerance_m=2e-6, height_tolerance_m=3e-6)
        footprint = box(0, 0, 2, 1)
        passage = Passage(SimpleNamespace(footprint=footprint), sampler, ())
        ballast = RailFormation(footprint, xy[:4], sampler)
        ground = np.array([[1.00000075, 0.4, 0.0]])

        self.assertEqual(
            sampler.sample(ground[:, :2]).reasons, ("ambiguous_projected_contact",)
        )
        np.testing.assert_allclose(passage.heights(ground), 0.02 * ground[:, 0])
        np.testing.assert_allclose(ballast.heights(ground), 0.02 * ground[:, 0])
        with self.assertRaisesRegex(ValueError, "complete floor"):
            passage.heights(np.array([[1.5, -0.2, 0.0]]))

    def test_ballast_rejects_overlapping_surfaces(self):
        lower = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0]])
        mesh = Mesh(
            np.vstack((lower, lower + [0, 0, 0.1])), np.array([[0, 1, 2], [3, 4, 5]])
        )
        footprint = Polygon(lower[:, :2])
        ballast = RailFormation(footprint, lower[:2, :2], SurfaceSampler(mesh))

        with self.assertRaisesRegex(ValueError, "Unresolved rail"):
            ballast.heights(np.array([[0.7, 0.3, 0.0]]))

    def test_dry_footway_and_raised_road_have_separate_usable_heights(self):
        footprint = box(-20, -5, 20, 5)
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 1.25, 0)
        crossing = WaterCrossing(footprint, span, box(-20, -3, 20, 3), 1)
        source = SimpleNamespace(
            height=lambda xy: np.where(
                abs(xy[:, 0]) < 16,
                -2,
                0.002 * xy[:, 1]
                + 0.035 * xy[:, 0]
                + 0.8 * np.exp(-(((xy[:, 1] - 57.4) / 6) ** 2)),
            ),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", box(-16, -150, 16, 150), {}),
                (
                    "transportation",
                    LineString([(-20, 0), (20, 0)]),
                    {"class": "secondary", "brunnel": "bridge", "layer": 1},
                ),
                (
                    "transportation",
                    LineString([(-120, 0), (-20, 0)]),
                    {"class": "secondary"},
                ),
                (
                    "transportation",
                    LineString([(20, 0), (120, 0)]),
                    {"class": "secondary"},
                ),
                (
                    "transportation",
                    LineString([(18, -100), (18, 100)]),
                    {"class": "path", "subclass": "footway"},
                ),
                (
                    "transportation",
                    LineString([(17, -8), (19, -8)]),
                    {"class": "path", "brunnel": "bridge", "layer": 1},
                ),
            ],
        )
        mesh = assemble(source, 150, crossings=[crossing])
        for y in np.linspace(-4.99, 4.99, 21):
            xy = (18, y)
            foot = support_height(mesh["sidewalk"], xy).max()
            underside = support_height(mesh["bridge deck"], xy).min()
            self.assertGreaterEqual(underside - foot, CLEARANCE_M)
            self.assertGreaterEqual(foot, -2 + FLOOR_ABOVE_WATER_M - 1e-6)
        for y in (-2.5, 0, 2.5):
            contact = (17.1, y)
            bank = support_height(mesh["ground"], contact).max()
            path = support_height(mesh["sidewalk"], contact).max()
            self.assertAlmostEqual(bank, path, places=5)
        sidewalk = support_height(mesh["sidewalk"], (18, -8))
        self.assertGreater(len(sidewalk), 0)
        self.assertLessEqual(np.ptp(sidewalk), 1e-6)
        stations = np.linspace(-59.9, 59.9, 601)
        for x in (17.2, 18, 18.8):
            z = [support_height(mesh["sidewalk"], (x, y)).max() for y in stations]
            self.assertLessEqual(
                np.max(abs(np.diff(z)) / np.diff(stations)), MAXIMUM_GRADE + 1e-5
            )
        for y in (-60, 60):
            for x in np.linspace(17.12, 18.88, 21):
                heights = support_height(mesh["sidewalk"], (x, y))
                self.assertGreater(len(heights), 1)
                self.assertAlmostEqual(np.ptp(heights), 0, places=5)
        for x in (-20, 20):
            left = support_height(mesh["road"], (x - 0.02, 0)).max()
            right = support_height(mesh["road"], (x + 0.02, 0)).max()
            self.assertLess(abs(left - right), 0.005)
