import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_envelope import FLAT_ROOF_DEPTH_M
from outshine.architecture.transport.bridge_approaches import (
    BridgeApproach,
    GroundRoadArm,
    MappedBridgeRamp,
)
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridge_passages import GRADE_CHANGE_PER_M
from outshine.architecture.transport.bridge_truss import (
    draw_double_deck_truss,
    draw_through_truss,
    truss_floor_recesses,
)
from outshine.architecture.transport.bridges import edge_guards
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.deck_grades import (
    deck_grade_control,
    fit_deck_grade,
)
from outshine.architecture.transport.passage_pavement import GroundSections
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED, RailRecipe
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.road_bridge_relays import (
    RoadBridgeRelay,
    road_bridge_relays,
)
from outshine.architecture.transport.road_bridges import (
    APPROACH_SLOPE_SAMPLE_M,
    _lower_routes,
    unresolved_road_crossings,
)
from outshine.architecture.transport.road_landing_profiles import fixed_join_curvature
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_portals import (
    RoutePortal,
    RouteRailBridgeFork,
)
from outshine.architecture.transport.route_tiles import geography, grid_point
from outshine.architecture.transport.stacked_bridge_approaches import (
    StackedBridgeApproach,
)
from outshine.architecture.transport.stacked_bridge_feeders import (
    BridgeFeeder,
    _feeders_clear,
    fit_feeders_over_rails,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.architecture.transport.viaduct_rail_forks import connect_viaduct_forks
from outshine.architecture.transport.viaduct_rail_landings import (
    _trim_landing_profile,
    connect_viaduct_turnouts,
    plan_viaduct_rail_landings,
)
from outshine.architecture.transport.viaduct_ramps import (
    _fit_fork as fit_ramp_fork,
)
from outshine.architecture.transport.viaduct_ramps import (
    _isolated_deck_end,
    fit_viaduct_ramps,
)
from outshine.architecture.transport.viaduct_road_landings import (
    fit_viaduct_road_landings,
)
from outshine.architecture.transport.viaduct_tracks import (
    ViaductTrack,
    draw_viaduct_tracks,
)
from outshine.architecture.transport.viaducts import (
    VEHICLE_CLEARANCE_M,
    Viaduct,
    _draw_shore,
    _guard_openings,
    carried_clearance,
    draw_viaduct,
    fit_viaduct,
    lift_road_viaduct,
    local_viaducts,
    viaduct_columns,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.terrain.lattice import terrain_grid
from outshine.world.mesh import assemble
from outshine.world.road_terrain import metres_at
from outshine.world.view import support_height


class ViaductTest(unittest.TestCase):
    def test_local_deck_lift_preserves_ties_and_raises_the_built_soffit(self):
        outline = shapely.box(-66, -5, 66, 5)
        deck = Viaduct(
            outline,
            outline,
            3,
            frozenset(),
            shapely.Polygon(),
            np.array([-66.0, 0.0]),
            np.array([1.0, 0.0]),
            132.0,
            8.0,
            -0.005,
            supports=(),
            outline_id=1,
        )
        opening = shapely.box(-6, -9, 6, 9)
        rise = 0.9
        maximum_grade = 0.07
        lifted = lift_road_viaduct(deck, opening, rise, maximum_grade)
        self.assertIsNotNone(lifted)
        contact = np.array([[-66.0, 0.0], [66.0, 0.0]])
        np.testing.assert_array_equal(lifted.height(contact), deck.height(contact))
        for point in contact:
            np.testing.assert_array_equal(
                lifted.surface_gradient(point), deck.surface_gradient(point)
            )
        stations = np.linspace(-66.0, 66.0, 1321)
        slopes = np.array(
            [lifted.surface_gradient(np.array([x, 0.0]))[0] for x in stations]
        )
        self.assertLessEqual(max(abs(slopes)), maximum_grade + 1e-12)
        self.assertLessEqual(
            max(abs(np.diff(slopes) / np.diff(stations))), GRADE_CHANGE_PER_M + 1e-10
        )
        source = SimpleNamespace(features=[], height=lambda xy: np.zeros(len(xy)))
        baseline = assemble(source, 70, (deck,))
        revised = assemble(source, 70, (lifted,))
        probes = np.c_[np.linspace(-6, 6, 37), np.zeros(37)]
        baseline_soffit = indexed_surface_elevations(baseline["bridge deck"])
        actual_soffit = indexed_surface_elevations(revised["bridge deck"])
        np.testing.assert_allclose(
            actual_soffit(probes) - baseline_soffit(probes), rise
        )
        np.testing.assert_array_equal(actual_soffit(contact), baseline_soffit(contact))

        occupied_tie = shapely.LineString([(-12, -4), (-12, 4)])
        self.assertIsNone(
            lift_road_viaduct(
                deck, opening, rise, maximum_grade, fixed_contacts=(occupied_tie,)
            )
        )
        self.assertIsNone(
            lift_road_viaduct(deck, shapely.box(-65, -9, -60, 9), rise, maximum_grade)
        )

    def test_outlined_deck_carries_a_skew_road_between_its_mouths(self):
        outline = shapely.box(-60, -20, 60, 20)
        main = shapely.LineString([(-60, -14), (60, -14)])
        arm = shapely.LineString([(25, 20), (60, 0)])
        interior = shapely.LineString([(-40, 14), (-24, -5)])
        crossing = shapely.LineString([(6, 20), (6, -20)])
        rail = shapely.LineString([(0, -40), (0, 40)])
        tags = {"class": "motorway", "layer": 1, "brunnel": "bridge"}
        lower = [(rail, {"class": "rail"})]

        def terrain(xy):
            return xy[:, 0] * 0.01

        base = fit_viaduct(
            outline, 1, [(main, tags)], lower, shapely.Polygon(), terrain
        )
        upper = [
            (axis, tags | {"id": key})
            for key, axis in enumerate((main, arm, interior, crossing), 1)
        ]
        visible_arm = shapely.LineString(arm.coords)
        deck = fit_viaduct(
            outline,
            1,
            upper,
            lower,
            shapely.Polygon(),
            terrain,
            visible_routes=[(visible_arm, tags | {"id": 2})],
        )
        self.assertIn(id(arm), deck.carriageways)
        self.assertIn(id(visible_arm), deck.carriageways)
        self.assertNotIn(id(interior), deck.carriageways)
        self.assertNotIn(id(crossing), deck.carriageways)
        self.assertTrue(deck.pavement.covers(arm))
        np.testing.assert_array_equal(
            deck.height(np.asarray(main.coords)), base.height(np.asarray(main.coords))
        )

    def test_selected_deck_owns_only_its_connected_source_outline(self):
        footprint = shapely.box(-24, -1.875, 24, 1.875)
        axis = shapely.LineString([(-23, 0), (23, 0)])
        mapped = shapely.MultiPolygon(
            [shapely.box(-24, -6, 24, 6), shapely.box(29, 5, 34, 9)]
        )
        tags = {"class": "bridge", "brunnel": "bridge", "layer": 1, "id": 81}
        deck = Viaduct(
            footprint,
            footprint,
            1,
            frozenset({id(axis)}),
            shapely.Polygon(),
            np.array([-24.0, 0.0]),
            np.array([1.0, 0.0]),
            48.0,
            4.0,
            0.0,
            outline_id=81,
        )
        source = SimpleNamespace(
            features=[
                ("transportation", mapped, tags),
                ("transportation", axis, tags | {"class": "motorway", "id": 82}),
            ],
            height=lambda xy: np.zeros(len(xy)),
        )
        world = assemble(source, 40, (deck,))
        road = indexed_surface_elevations(world["road"])
        self.assertAlmostEqual(road([[0.0, 0.0]])[0], 4.0)
        self.assertFalse(np.isfinite(road([[0.0, 5.0]])[0]))
        self.assertFalse(np.isfinite(road([[0.0, 2.2]])[0]))
        self.assertTrue(np.isfinite(road([[32.0, 7.0]])[0]))

    def test_unfitted_bridge_caps_leave_running_rail_clear(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                (
                    "transportation",
                    shapely.LineString([(0, -44), (0, 44)]),
                    {"class": "rail", "subclass": "rail"},
                ),
                (
                    "transportation",
                    shapely.box(-15, -6, 15, 6),
                    {"class": "bridge", "brunnel": "bridge", "layer": 1, "id": 1},
                ),
                (
                    "transportation",
                    shapely.LineString([(-12, 8), (12, 8)]),
                    {
                        "class": "path",
                        "subclass": "footway",
                        "brunnel": "bridge",
                        "id": 2,
                    },
                ),
                (
                    "transportation",
                    shapely.box(20, 14, 25, 20),
                    {"class": "bridge", "brunnel": "bridge", "layer": 1, "id": 3},
                ),
            ],
        )
        world = assemble(source, 45)
        self.assertEqual(
            {cap.source_id for cap in world.architecture.rejected_bridge_caps}, {1, 2}
        )
        road = indexed_surface_elevations(world["road"])
        self.assertFalse(np.isfinite(road([[0, 0]])).any())
        self.assertTrue(np.isfinite(road([[22, 17]])).all())
        rail = indexed_surface_elevations(world["rail head"])
        self.assertTrue(np.isfinite(rail([[0.75, 0], [0.75, 8]])).all())

    def test_complementary_lanes_share_one_deck_without_using_track_or_walk_space(self):
        outline = shapely.box(-50, -7, 50, 7)
        tags = {"class": "minor", "brunnel": "bridge", "oneway": 1, "width": "1"}
        westbound = shapely.LineString([(50, -3), (-50, -3)])
        eastbound = shapely.LineString([(-50, 3), (50, 3)])
        track = shapely.LineString([(-50, 0), (50, 0)])
        walk = shapely.LineString([(-50, 5), (50, 5)])
        crossing = shapely.LineString([(0, -18), (0, 18)])
        primary = (westbound, tags | {"id": 1, "layer": 1})
        candidate = (eastbound, tags | {"id": 2, "layer": 2})
        other = [
            (track, {"class": "rail", "layer": 1, "brunnel": "bridge"}),
            (walk, {"class": "path", "subclass": "footway", "layer": 1}),
        ]
        lower = [(crossing, {"class": "secondary"})]

        def deck_for(road):
            return fit_viaduct(
                outline,
                1,
                [primary, road, *other],
                lower,
                shapely.Polygon(),
                lambda xy: np.zeros(len(xy)),
            )

        deck = deck_for(candidate)
        self.assertEqual(deck.shared_road_sources, {2})
        self.assertTrue(deck.pavement.covers(eastbound))
        self.assertTrue(deck.pavement.covers(westbound))
        self.assertEqual(len(deck.walks), 1)
        self.assertEqual(len(deck.tracks), 1)
        self.assertGreaterEqual(deck.soffit(np.array([[0.0, 3.0]]))[0], 4.8)
        self.assertEqual(
            unresolved_road_crossings(
                [candidate, *lower],
                [(1, deck.pavement)],
                outline,
                shared_decks={id(eastbound): deck.pavement},
            ),
            {},
        )
        self.assertTrue(
            unresolved_road_crossings(
                [candidate, *lower], [(1, deck.pavement)], outline
            )
        )
        approach = shapely.LineString([(-50, 3), (60, 3)])
        extra_crossing = shapely.LineString([(55, -18), (55, 18)])
        (outside,) = unresolved_road_crossings(
            [(approach, candidate[1]), *lower, (extra_crossing, lower[0][1])],
            [(1, deck.pavement)],
            outline.buffer(20),
            shared_decks={id(approach): deck.pavement},
        )[id(approach)]
        self.assertTrue(outside.crossings.equals(shapely.Point(55, 3)))

        for y, oneway in [(0.5, 1), (5.0, 1), (-3.0, 1), (3.0, -1)]:
            axis = shapely.LineString([(-50, y), (50, y)])
            rejected = deck_for((axis, candidate[1] | {"oneway": oneway}))
            self.assertFalse(rejected.shared_road_sources)

    def test_layered_ramps_share_a_deck_seat_and_fitted_ground_crossing(self):
        bridge = ("land", 1, "bridge", "", False)
        raised = ("land", 1, "", "", False)
        ground = ("land", 0, "", "", False)
        modes = frozenset({"motor"})
        scale = 100_000

        def node(x, y, domain):
            return RouteNode(grid_point(x / scale, y / scale), domain)

        def project(lon, lat):
            return scale * np.column_stack((lon, lat))

        fork = node(-13, 0, bridge)
        main = RoutePath(
            ((14, 0, 0), 1),
            RouteAttributes("secondary", bridge, (1, -1), modes, ()),
            (node(-105, 0, bridge), fork, node(0, 0, bridge)),
        )
        exit_road = RoutePath(
            ((14, 0, 0), 2),
            RouteAttributes("secondary", bridge, (1,), modes, ()),
            (fork, node(0, 4, bridge)),
        )
        relays = tuple(
            RoadBridgeRelay(
                path.nodes[-1],
                (node(0, y, raised), node(60, end, raised)),
                node(60, end, ground),
                (("class", "secondary"), ("oneway", oneway)),
                inbound,
                modes,
            )
            for path, y, end, inbound, oneway in (
                (main, 0, 0, modes, 0),
                (exit_road, 4, 15, frozenset(), 1),
            )
        )
        parent = shapely.LineString(
            project(*np.asarray([geography(n.point) for n in main.nodes]).T)
        )
        outline = shapely.box(-110, -5, 0.001, 7)
        deck = Viaduct(
            outline,
            route_area(parent, 6.5),
            1,
            frozenset({id(parent)}),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            110,
            5.0,
            0,
            supports=(),
        )
        walk = shapely.LineString([(43, -9), (43, 24)])
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            metric=project,
            road_bridge_graph=SimpleNamespace(
                bridge_road_paths=(main, exit_road), road_bridge_relays=relays
            ),
            viaduct_context=(
                ("transportation", walk, {"class": "path", "subclass": "footway"}),
            ),
            features=(("transportation", parent, {"class": "secondary"}),),
        )
        extent = shapely.box(-120, -25, 90, 28)
        grid = terrain_grid(source, 140)
        revised = fit_viaduct_ramps(source, (deck,), extent, (), *grid, ())
        (ramp,) = revised[id(deck)].shore_approaches
        self.assertGreater(ramp.walks.area, 0)
        for relay in relays:
            axis = shapely.LineString(
                project(*np.asarray([geography(n.point) for n in relay.course]).T)
            )
            cross = shapely.get_coordinates(axis.intersection(walk))
            self.assertAlmostEqual(ramp.heights(cross)[0], 0.0)
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    axis, np.linspace(0.01, axis.length - 0.01, 61)
                )
            )
            self.assertTrue(np.isfinite(ramp.heights(points)).all())

    def test_viaduct_uses_ground_beyond_the_layered_receiving_road(self):
        bridge = ("land", 1, "bridge", "", False)
        lowered = ("land", -1, "", "", False)
        ground = ("land", 0, "", "", False)
        tags = {"class": "secondary", "oneway": 1}
        modes = frozenset({"motor"})
        scale = 100_000

        def project(lon, lat):
            return scale * np.column_stack((lon, lat))

        def way(i, domain, start, stop, props):
            return RoutePath(
                ((14, 0, 0), i),
                RouteAttributes("secondary", domain, (1,), modes, tuple(props.items())),
                tuple(
                    RouteNode(grid_point(x / scale, 0), domain) for x in (start, stop)
                ),
            )

        paths = (
            way(1, bridge, -105, 0, tags | {"brunnel": "bridge", "layer": 1}),
            way(2, lowered, 0, 22, tags | {"layer": -1}),
            way(3, ground, 22, 132, tags),
        )
        relays = road_bridge_relays(paths)
        self.assertEqual(len(relays), 1)
        graph = RouteGraph(paths, (), (), (), (), road_bridge_relays=relays)
        features = tuple(
            (
                "transportation",
                shapely.LineString(
                    project(
                        *np.asarray([geography(node.point) for node in path.nodes]).T
                    )
                ),
                dict(path.attributes.tags),
            )
            for path in paths
        )
        outline = shapely.box(-110, -5, 0.001, 5)
        deck = Viaduct(
            outline,
            route_area(features[0][1], 3.25),
            1,
            frozenset({id(features[0][1])}),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            110,
            5.0,
            0,
            supports=(),
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            metric=project,
            road_bridge_graph=graph,
            features=features,
            viaduct_context=features,
            optimize_bridge_surfaces=False,
        )
        world = assemble(source, 145, (deck,))
        road = indexed_surface_elevations(world["road"])
        stations = np.arange(-3.0, 96.25, 0.25)
        samples = np.c_[stations, np.zeros_like(stations)]
        heights = road(samples)
        self.assertTrue(np.isfinite(heights).all())
        self.assertLessEqual(abs(np.diff(heights)).max() / 0.25, 0.12001)
        self.assertGreater(road(np.array([[22, 0]]))[0], 0.1)
        self.assertAlmostEqual(heights[-1], 0.0, delta=1e-6)
        for x in (1, 10, 18):
            levels = support_height(world["road"], (x, 0))
            self.assertAlmostEqual(levels.min(), levels.max(), delta=1e-6)
        for x in (23, 30, 45):
            for y in (-2.8, 2.8):
                levels = support_height(world["road"], (x, y))
                self.assertGreater(levels.min(), 0.1)
                self.assertAlmostEqual(levels.min(), levels.max(), delta=1e-6)

    def test_off_ramp_reaches_ground_before_a_mapped_footway(self):
        axis = shapely.LineString([(-98, 0), (0.2, 0)])
        road = shapely.LineString([(0.2, 0), (75, 0)])
        footway = shapely.LineString([(30, -8), (30, 8)])
        footprint = shapely.box(-100, -4, 0, 4)
        extent = shapely.box(-120, -20, 100, 20)
        deck = Viaduct(
            footprint,
            route_area(axis, 3.25).intersection(footprint),
            1,
            frozenset({id(axis)}),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            100,
            4.1,
            0.0,
            supports=(),
        )
        tags = {"class": "secondary", "oneway": 1, "ramp": 1}
        port = BridgeApproach(
            np.asarray(road.coords), False, True, road=GroundRoadArm(road, 3.25, 0.12)
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=({(1, (0.2, 0)): port}, ()),
            features=(("transportation", axis, tags),),
            viaduct_context=(
                ("transportation", road, tags),
                ("transportation", footway, {"class": "path", "subclass": "footway"}),
            ),
        )
        vertices, quads = terrain_grid(source, 130)
        raised = vertices + np.array([0.0, 0.0, 0.04])
        receiving = GroundSections(raised, quads, lambda xy: np.full(len(xy), 0.04), ())
        revised = fit_viaduct_ramps(
            source,
            (deck,),
            extent,
            (),
            vertices,
            quads,
            (),
            ground_sections=lambda: receiving,
        )
        (ramp,) = revised[id(deck)].shore_approaches
        self.assertTrue(ramp.footprint.covers(shapely.Point(0.2, 0)))
        self.assertGreater(ramp.footprint.distance(route_area(footway, 1.8)), 1.9)
        first, _, end, _ = ramp.footprint.bounds
        x = np.linspace(first + 0.01, end - 0.01, 401)
        elevations = ramp.heights(np.c_[x, np.zeros(len(x))])
        self.assertTrue(np.isfinite(elevations).all())
        self.assertAlmostEqual(elevations[0], 4.1)
        self.assertAlmostEqual(elevations[-1], 0.04)
        self.assertLessEqual(np.max(abs(np.diff(elevations) / np.diff(x))), 0.120001)

    def test_ramp_replacement_reclaims_only_the_isolated_end_of_the_deck(self):
        stem = shapely.LineString([(4, 0), (13, -6), (26, -7), (30, -7)])
        deck = shapely.union_all(
            [
                shapely.box(0, -2, 35, 9),
                shapely.box(0, -10, 14, 3),
                shapely.box(12, -10, 27, -5),
            ]
        )
        main = shapely.box(0, 1, 35, 8)
        root = shapely.box(0, -4, 8, 4)
        end = _isolated_deck_end(stem, deck, main, 2.0, root)
        self.assertTrue(end.covers(shapely.Point(25, -9)))
        self.assertFalse(end.intersects(main))
        footway = shapely.box(10, -10, 27, -9)
        self.assertTrue(
            _isolated_deck_end(stem, deck, main.union(footway), 2.0, root).is_empty
        )

    def test_ramp_removes_the_skew_deck_edge_from_the_driving_envelope(self):
        outline = shapely.Polygon(
            [(-8, -8), (11.6980768, -8), (19.3074085, 8), (-8, 8)]
        )
        ramp_area = shapely.box(1, -5, 25, 5)

        def approach(area, replaced=None):
            top = patch_mesh(area, lambda xy: 4.0 - 0.16 * (xy[:, 0] - 1), [0, 0], 2)
            return StackedBridgeApproach(
                area,
                area,
                shapely.Polygon(),
                (),
                top,
                close_surface(top, 1.0),
                np.empty((0, 4, 3)),
                replaced_surface=replaced,
                guard_runs=(),
            )

        deck = Viaduct(
            outline,
            outline,
            1,
            frozenset(),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            27,
            4,
            0,
            supports=(),
            shore_approaches=(
                approach(shapely.box(-15, -15, -14, -14)),
                approach(ramp_area, outline.intersection(ramp_area)),
            ),
        )
        meshes = MeshBuffers()
        draw_viaduct(meshes, deck, lambda xy: np.zeros(len(xy)))
        vertices, faces = map(np.asarray, meshes["bridge deck"])
        triangles = vertices[faces]
        old_slab = triangles[triangles[:, :, 2].min(axis=1) >= 3]
        plan = shapely.convex_hull(shapely.multipoints(old_slab[:, :, :2]))
        self.assertFalse(
            shapely.intersects(plan, shapely.LineString([(12, 0), (19, 0)])).any()
        )

    def test_shore_pavement_preserves_its_boundary_with_line_contacts(self):
        footprint = shapely.box(0, 0, 4, 4)
        paving = shapely.box(0.3, 0, 3.1, 4)
        contact = shapely.LineString([(4, 0), (5, 0)])
        top = patch_mesh(footprint, lambda xy: xy[:, 0] * 0.05, [0, 0], 2)
        empty = shapely.Polygon()
        approach = StackedBridgeApproach(
            footprint,
            paving,
            empty,
            (),
            top,
            close_surface(top, 1.0),
            np.empty((0, 4, 3)),
        )
        meshes = MeshBuffers()
        _draw_shore(meshes, approach, contact, empty)
        vertices, faces = map(np.asarray, meshes["road"])
        emitted = shapely.union_all(shapely.polygons(vertices[faces, :2]))
        self.assertLess(emitted.symmetric_difference(paving).area, 1e-10)

    def test_off_ramp_fork_descends_over_a_lower_road_to_both_ground_arms(self):
        stem = shapely.LineString([(0, 0), (23, -5), (88, -16), (118, -20)])
        arms = (
            shapely.LineString([(118, -20), (162, -31)]),
            shapely.LineString([(118, -20), (153, -13)]),
        )
        main = route_area(shapely.LineString([(-10, 0), (120, 0)]), 6.5)
        crossing = shapely.LineString([(65, -40), (65, 3)])
        footprint = shapely.box(-10, -26, 117, 6)
        deck = Viaduct(
            footprint,
            main,
            1,
            frozenset(),
            route_area(crossing, 4),
            np.zeros(2),
            np.array([1.0, 0.0]),
            127,
            6.5,
            0.0,
            supports=(),
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            viaduct_context=(("transportation", crossing, {"class": "service"}),),
        )
        grid = terrain_grid(source, 175)
        tags = {"class": "secondary", "oneway": 1, "ramp": 1}
        courses = tuple((axis, tags) for axis in (stem, *arms))
        lower = SimpleNamespace(
            footprint=route_area(crossing, 4), heights=lambda xyz: xyz[:, 2] + 0.24
        )
        result = fit_ramp_fork(
            source, deck, courses, main, shapely.Polygon(), *grid, ((lower, "road"),)
        )
        self.assertIsNotNone(result)
        (ramp,) = result.shore_approaches
        self.assertAlmostEqual(ramp.heights(np.array([[0.01, -0.002]]))[0], 6.5)
        y = stem.intersection(crossing).y
        self.assertGreaterEqual(ramp.soffit(np.array([[65, y]]))[0] - 0.24, 4.8)
        self.assertTrue(footprint.covers(ramp.replaced_surface))
        for axis in (stem, *arms):
            metres = np.linspace(0.01, axis.length - 0.01, 301)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, metres))
            elevations = ramp.heights(xy)
            self.assertTrue(np.isfinite(elevations).all())
            self.assertLessEqual(
                np.max(abs(np.diff(elevations) / np.diff(metres))), 0.120001
            )
        for arm in arms:
            point = shapely.get_coordinates(arm.interpolate(arm.length - 0.001))
            self.assertAlmostEqual(ramp.heights(point)[0], 0.035, delta=0.00013)
        buffers = MeshBuffers()
        draw_viaduct(buffers, result, source.height)
        vertices, faces = map(np.asarray, buffers["bridge metal"])
        guard_plan = shapely.polygons(vertices[faces, :2])
        for axis in (stem, *arms):
            self.assertFalse(shapely.intersects(guard_plan, axis).any())
        blocked = shapely.box(106, -24, 115, -17)
        self.assertIsNone(fit_ramp_fork(source, deck, courses, main, blocked, *grid))

    def test_bridge_fork_carries_a_running_route_through_the_deck_seat(self):
        domain = ("rail", 0, "", "", False)
        tip, east, branch = (RouteNode((i << 35, 0), domain) for i in range(3))
        positions = {
            geography(tip.point): (0, 0),
            geography(east.point): (145, 0),
            geography(branch.point): (145, 12),
        }
        graph = SimpleNamespace(
            rail_paths=(),
            portals=(),
            rail_bridge_forks=(
                RouteRailBridgeFork(
                    tip,
                    replace(tip, domain=("rail", 1, "bridge", "", False)),
                    (east.point, branch.point),
                ),
            ),
        )
        track = ViaductTrack(shapely.LineString([(-42, 0), (0, 0)]), RailRecipe())
        deck = SimpleNamespace(
            footprint=shapely.box(-44, -4, 0, 4),
            outline_layer=1,
            tracks=(track,),
            lane_space=shapely.Polygon(),
            walks=(),
            height=lambda xy: np.full(len(xy), 3.0),
        )
        source = SimpleNamespace(
            metric=lambda lon, lat: np.asarray(
                [positions[x, y] for x, y in np.broadcast(lon, lat)]
            ),
            rail_design_for=lambda _: SimpleNamespace(track=track.recipe),
        )
        courses = tuple(
            (
                (tip, node),
                shapely.LineString([(0, 0), positions[geography(node.point)]]),
            )
            for node in (east, branch)
        )
        extent = shapely.box(-45, -5, 130, 25)
        (fork,) = connect_viaduct_forks(
            source,
            (deck,),
            (),
            (),
            courses,
            graph,
            extent,
            deck.footprint,
            lambda xy: np.zeros(len(xy)),
            (),
            (deck,),
        )
        self.assertLess(fork.land_bed.intersection(deck.footprint).area, 1e-6)
        self.assertTrue(fork.deck_bed.covers(shapely.Point(-15, 0)))
        rails = [
            indexed_surface_elevations((v, f))
            for material, v, f in fork.products
            if material == "rail head"
        ]
        route = fork.formation.running_axes[0]
        self.assertAlmostEqual(route.coords[-1][1], 0.0)
        x = np.linspace(-20, 120, 1401)
        for lateral in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
            supported = np.isfinite(
                [mesh(np.c_[x, np.full_like(x, lateral)]) for mesh in rails]
            )
            self.assertTrue(supported.any(axis=0).all())

    def test_rail_landing_trim_keeps_exact_portal_without_duplicate_station(self):
        axis = np.array([[0, 0], [8, 0], [12, 0.8], [18, 2]])
        portal = (12.00000003, 0.800000006)
        continuation = shapely.LineString([portal, (18, 2)])
        clipped = _trim_landing_profile(
            (axis, axis[1:], None, shapely.box(0, -2, 18, 3.5), None), continuation
        )
        self.assertIsNotNone(clipped)
        rail, ground, _, _, _ = clipped
        np.testing.assert_array_equal(rail, [axis[0], axis[1], portal])
        np.testing.assert_array_equal(ground, [axis[1], portal])

        turn = shapely.LineString([portal, (18, 2.3)])
        aligned = _trim_landing_profile(
            (axis, axis[1:], None, shapely.box(0, -2, 18, 3.5), None),
            turn,
            match_heading=True,
        )
        self.assertIsNotNone(aligned)
        rail, _, terminal, _, _ = aligned
        np.testing.assert_array_equal(rail[-1], portal)
        heading = rail[-1] - rail[-2]
        outward = np.subtract(turn.coords[1], turn.coords[0])
        np.testing.assert_allclose(
            heading / np.linalg.norm(heading), outward / np.linalg.norm(outward)
        )
        np.testing.assert_allclose(terminal.mean(axis=0), portal)

    def test_vertical_transition_is_shared_by_road_ballast_and_rails(self):
        controls = deck_grade_control(
            {
                "start_lon_lat": [0, 0],
                "end_lon_lat_elevation_m": [0.14, 0, 7.8],
                "transition_m": 24,
            }
        )
        grade = fit_deck_grade(
            controls,
            lambda lon, lat: 1000 * np.column_stack((lon, lat)),
            0,
            (10.0, np.zeros(2)),
        )
        rectangle = shapely.box(-35, -7, 150, 7)
        road = shapely.box(-35, -6, 150, -2)
        track = ViaductTrack(shapely.LineString([(-32, 2), (147, 2)]), RailRecipe())
        deck = Viaduct(
            rectangle,
            road,
            2,
            frozenset(),
            shapely.Polygon(),
            np.array([-35.0, 0.0]),
            np.array([1.0, 0.0]),
            185,
            10.0,
            0.0,
            supports=(),
            tracks=(track,),
            lane_space=road,
            deck_grade=grade,
        )
        world = MeshBuffers()
        draw_viaduct(
            world, deck, lambda points: np.zeros(len(points)), extent=rectangle
        )
        self.assertAlmostEqual(deck.height([-2, 0]), 10)
        self.assertAlmostEqual(deck.height([140, 0]), 7.8)
        self.assertLess(
            np.linalg.norm(deck.surface_gradient([140, 0])), MAXIMUM_RAIL_GRADE
        )
        station = np.arange(-24.0, 142.0, 0.25)
        for material, lateral, offset in (
            ("road", -4, 0),
            ("rail ballast", 2, BALLAST_DEPTH),
            (
                "rail head",
                2 - track.recipe.gauge_m / 2 - 0.035,
                BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
            ),
        ):
            points = np.column_stack((station, np.full(len(station), lateral)))
            actual = indexed_surface_elevations(world[material])(points)
            np.testing.assert_allclose(actual, deck.height(points) + offset, atol=0.002)

    def test_equal_width_stacked_roads_keep_asphalt_across_a_way_split(self):
        outline = shapely.box(-30, -10, 30, 10)
        wet = shapely.box(-8, -12, 8, 12)
        axes = [(-24, -3), (0, 0), (24, -3)]
        deck_tags = {"class": "bridge", "brunnel": "bridge", "layer": 1}
        road_tags = {"class": "motorway", "brunnel": "bridge", "width": "7.5"}
        features = [
            ("transportation", outline, deck_tags),
            ("water", wet, {}),
            ("transportation", shapely.LineString(axes), road_tags | {"layer": 1}),
            *(
                ("transportation", shapely.LineString(pair), road_tags | {"layer": 2})
                for pair in (axes[:2], axes[1:])
            ),
        ]
        height = lambda xy: np.zeros(len(xy))
        _, upper = local_viaducts(features, outline, height)
        meshes = MeshBuffers()
        draw_viaduct(meshes, upper, height, extent=outline)
        vertices, faces = map(np.asarray, meshes["road"])
        built = shapely.union_all(shapely.polygons(vertices[faces, :2]))
        expected = route_area(shapely.LineString(axes), 7.5).intersection(
            shapely.box(-4, -10, 4, 10)
        )
        self.assertLess(expected.difference(built).area, 1e-6)

    def test_stacked_deck_keeps_mapped_path_width_and_surface(self):
        outline = shapely.box(-30, -10, 30, 10)
        deck_tags = {"class": "bridge", "brunnel": "bridge", "layer": 1}
        road_tags = {"class": "primary", "brunnel": "bridge", "width": "7.5"}
        path_tags = {"class": "path", "brunnel": "bridge", "layer": 1, "width": "3.8"}
        features = [
            ("transportation", outline, deck_tags),
            ("water", shapely.box(-8, -12, 8, 12), {}),
            *(
                (
                    "transportation",
                    shapely.LineString([(-30, 0), (30, 0)]),
                    road_tags | {"layer": level},
                )
                for level in (1, 2)
            ),
            (
                "transportation",
                shapely.LineString([(-30, 7), (30, 7)]),
                path_tags | {"subclass": "cycleway", "surface": "concrete"},
            ),
            (
                "transportation",
                shapely.LineString([(-30, -7), (30, -7)]),
                path_tags | {"subclass": "pedestrian", "surface": "paving_stones"},
            ),
        ]
        height = lambda xy: np.zeros(len(xy))
        lower, upper = local_viaducts(features, outline, height)
        meshes = MeshBuffers()
        draw_viaduct(meshes, lower, height, extent=outline)
        draw_viaduct(meshes, upper, height, extent=outline, lower=lower)
        for material, y in (("sidewalk", 7), ("paving", -7)):
            points = np.array([[0, y + 1.8], [0, y - 1.8], [0, y + 2.0]])
            levels = indexed_surface_elevations(meshes[material])(points)
            np.testing.assert_allclose(levels[:2], lower.height(points[:2]))
            self.assertFalse(np.isfinite(levels[2]))

    def test_stacked_viaduct_markings_keep_their_level_and_dash_phase(self):
        outline = shapely.box(-20, -8, 20, 8)
        wet = shapely.box(-7, -12, 7, 12)
        road = {"class": "motorway", "brunnel": "bridge", "oneway": 1}
        features = (
            (
                "transportation",
                outline,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            ("water", wet, {}),
            (
                "transportation",
                shapely.LineString([(-20, 0), (0.7, 0)]),
                road | {"layer": 2, "lanes": "2"},
            ),
            (
                "transportation",
                shapely.LineString([(0.7, 0), (20, 0)]),
                road | {"layer": 2, "lanes": "2"},
            ),
            (
                "transportation",
                shapely.LineString([(-20, 0), (20, 0)]),
                road | {"layer": 1, "lanes": "1", "width": "3.75"},
            ),
            (
                "transportation",
                shapely.LineString([(-20, 5), (20, 5)]),
                road | {"layer": 1, "lane_markings": "no", "width": "3"},
            ),
        )
        height = lambda xy: np.zeros(len(xy))
        extent = shapely.box(-21, -9, 21, 9)
        lower, upper = local_viaducts(features, extent, height)
        self.assertGreater(upper.elevation, lower.elevation)
        for deck in (lower, upper):
            meshes = MeshBuffers()
            draw_viaduct(meshes, deck, height, extent=extent, lower=lower)
            paint = indexed_surface_elevations(meshes["pavement paint"])
            edge = 1.675 if deck is lower else 3.55
            self.assertAlmostEqual(
                paint(np.array([[4.0, edge]]))[0], deck.elevation + 0.008
            )
            centre = paint(np.array([[0.8, 0], [2.0, 0]]))
            if deck is upper:
                self.assertAlmostEqual(centre[0], deck.elevation + 0.008)
            else:
                self.assertTrue(np.isneginf(centre[0]))
                self.assertTrue(
                    np.isneginf(paint(np.array([[5.0, 3.7], [5.0, 6.3]]))).all()
                )
            self.assertTrue(np.isneginf(centre[1]))

    def test_recessed_truss_floor_keeps_full_depth_bearings_and_surface(self):
        outline = shapely.box(-36, -9, 36, 9)
        road = shapely.box(-36, -3.5, 36, 3.5)
        lower = Viaduct(
            outline,
            road,
            2,
            frozenset(),
            shapely.Polygon(),
            np.array([-36.0, 0.0]),
            np.array([1.0, 0.0]),
            72.0,
            6.0,
            0.0,
            supports=(),
            stack_spacing=0.0,
            outline_id=17,
            stack_footprint=outline,
        )
        upper = replace(lower, elevation=12.0, outline_layer=3, stack_spacing=6.0)
        lower = replace(
            lower, footprint=outline.difference(shapely.box(-18, 2, -13, 4))
        )
        self.assertEqual(lower.stack_key, upper.stack_key)
        self.assertNotEqual(replace(upper, outline_layer=4).stack_key, lower.stack_key)

        extent = shapely.box(-12, -6, 14, 6)
        recess = truss_floor_recesses(
            outline, upper, extent, SLAB_DEPTH, spacing=upper.stack_spacing
        )
        whole = truss_floor_recesses(
            outline, upper, None, SLAB_DEPTH, spacing=upper.stack_spacing
        )
        self.assertGreater(recess.intersection(extent).area, 0.4 * extent.area)
        self.assertLess(
            recess.symmetric_difference(whole).intersection(extent).area, 1e-8
        )
        sample = recess.intersection(extent).representative_point()
        bearing = extent.difference(recess).representative_point()
        xy = np.asarray([sample.coords[0], bearing.coords[0]])
        meshes = MeshBuffers()
        draw_viaduct(meshes, upper, lower.height, extent=extent, lower=lower)
        points, faces = map(np.asarray, meshes["bridge deck"])
        triangles = points[faces, :2]
        a, b = (triangles[:, 1:] - triangles[:, :1]).transpose(1, 0, 2)
        underside = faces[a[:, 0] * b[:, 1] < a[:, 1] * b[:, 0] - 1e-8]
        z = indexed_surface_elevations((points, underside))(xy)
        np.testing.assert_allclose(
            z, upper.elevation - SLAB_DEPTH * np.array([0.5, 1.0])
        )
        self.assertAlmostEqual(
            indexed_surface_elevations(meshes["road"])([[0, 0]])[0], upper.elevation
        )

    def test_fitted_viaduct_end_guards_unused_edge_and_keeps_road_and_rail_open(self):
        outline = shapely.box(-20, -5, 20, 5)
        road = shapely.box(-20, -3, 20, -2)
        tracks = shapely.box(-20, -1.25, 20, 1.25)
        mouth = shapely.LineString([(20, -3), (20, -2)])
        deck = SimpleNamespace(
            direction=np.array([1.0, 0.0]),
            length=40.0,
            lane_space=road,
            shore_approaches=(SimpleNamespace(crosses_deck=True, joins=(mouth,)),),
            height=lambda xy: np.full(len(xy), 4.0),
        )
        meshes = MeshBuffers()
        edge_guards(
            meshes,
            outline,
            deck,
            _guard_openings(outline, deck, (), tracks),
            all_edges=True,
            join_corners=True,
        )
        guard = indexed_surface_elevations(meshes["bridge metal"])
        points = np.array([[19.92, 3], [19.92, -2.5], [19.92, 0], [-19.92, 3]])
        actual = guard(points)
        self.assertAlmostEqual(actual[0], 5.05)
        self.assertTrue(np.isneginf(actual[1:]).all())

    def test_joined_carriageways_keep_two_ports_open_on_a_segmented_deck_end(self):
        outline = shapely.Polygon(
            [(-20, -10), (20, -10), (20, -4), (20, 4), (20, 10), (-20, 10)]
        )
        pavement = shapely.union_all(
            [shapely.box(-20, -8, 18, -5), shapely.box(-20, 5, 18, 8)]
        )
        joined = shapely.union_all(
            [shapely.box(16, -8, 20, -5), shapely.box(16, 5, 20, 8)]
        )
        deck = Viaduct(
            outline,
            pavement,
            1,
            frozenset(),
            shapely.Polygon(),
            np.array([-20.0, 0.0]),
            np.array([1.0, 0.0]),
            40.0,
            4.0,
            0.0,
            lane_space=pavement,
        )
        meshes = MeshBuffers()
        draw_viaduct(meshes, deck, lambda xy: np.zeros(len(xy)), joined_pavement=joined)
        guard = indexed_surface_elevations(meshes["bridge metal"])
        np.testing.assert_allclose(guard([[19.92, -9], [19.92, 0], [19.92, 9]]), 5.05)
        ports = np.array([[19.92, -6.5], [19.92, 6.5]])
        self.assertTrue(np.isneginf(guard(ports)).all())
        self.assertTrue(np.isneginf(guard([[-19.92, 0]])).all())
        road = indexed_surface_elevations(meshes["road"])
        np.testing.assert_allclose(road(ports), 4.0)

    def test_road_landing_extends_paving_and_preserves_the_adjacent_track(self):
        carried = shapely.LineString([(-80, 0), (0.15, 0)])
        ground = shapely.LineString([(0.15, 0), (40, 0)])
        outline = shapely.box(-80, -8, 0, 8)
        pavement = shapely.box(-80, -0.5, -0.12, 0.5)
        deck = Viaduct(
            outline,
            pavement,
            1,
            frozenset({id(carried)}),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            80.0,
            4.0,
            0.0,
            lane_space=pavement,
            steel_truss=True,
        )
        arms = tuple(
            GroundRoadArm(shapely.LineString([(40, 0), (86, y)]), 3.25, 0.12)
            for y in (-22, 22)
        )
        approach = BridgeApproach(
            np.asarray(ground.coords),
            True,
            False,
            arms,
            road=GroundRoadArm(ground, 2.75, 0.16),
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=({(1, (0.15, 0)): approach}, ()),
            features=(),
            viaduct_context=(
                ("transportation", carried, {"class": "minor", "width": "1"}),
            ),
        )
        rail_axis = np.array([[-80.0, 4.5], [30.0, 4.5]])
        rail = SimpleNamespace(
            deck=deck,
            deck_bed=shapely.box(-80, 3, 0, 6),
            land_bed=shapely.box(0, 3, 30, 6),
            formation=SimpleNamespace(centreline=rail_axis),
        )
        extent = shapely.box(-100, -100, 100, 100)
        grid = terrain_grid(source, 100)
        fitted = fit_viaduct_road_landings(
            source, (rail,), (deck,), extent, shapely.Polygon(), *grid
        )[id(deck)]
        (landing,) = fitted.shore_approaches
        self.assertTrue(fitted.pavement.covers(shapely.Point(-0.05, 0)))
        self.assertFalse(landing.footprint.intersects(rail.land_bed))
        self.assertTrue(len(landing.retaining))
        xy = np.c_[np.linspace(0.01, 38, 130), np.full(130, 0.3)]
        heights = landing.heights(xy)
        self.assertTrue(np.isfinite(heights).all())
        self.assertGreater(heights[0], 3.99)
        self.assertLess(heights[-1], heights[0])
        self.assertTrue(landing.guard_runs)
        meshes = MeshBuffers()
        _draw_shore(meshes, landing, landing.pavement, shapely.Polygon())
        verts, faces = map(np.asarray, meshes["bridge metal"])
        metal = shapely.union_all(shapely.polygons(verts[faces, :2]))
        self.assertLess(metal.intersection(landing.pavement).area, 1e-9)
        self.assertFalse(metal.intersects(rail.land_bed))
        self.assertFalse(metal.intersects(shapely.union_all(landing.joins)))
        run = max(landing.guard_runs, key=lambda edge: edge.length)
        a, b = np.asarray(run.coords)[:2]
        along = b[:2] - a[:2]
        outside = along[::-1] * [1, -1] / np.linalg.norm(along)
        middle = (a + b) / 2
        guard = indexed_surface_elevations(meshes["bridge metal"])
        self.assertAlmostEqual(
            guard((middle[:2] + 0.016 * outside)[None])[0], middle[2] + 1.05
        )

    def test_dedicated_busway_descends_to_the_mapped_ground_before_its_junction(self):
        carried = shapely.LineString([(-45, 0), (0.12, 0)])
        ground = shapely.LineString([(0.12, 0), (16, -2), (135, 2)])
        outline = shapely.box(-45, -6, 0, 6)
        pavement = shapely.box(-45, -1.7, 0, 1.7)
        deck = Viaduct(
            outline,
            pavement,
            1,
            frozenset({id(carried)}),
            shapely.box(-16, -6, -10, 6),
            np.zeros(2),
            np.array([1.0, 0.0]),
            45.0,
            6.2,
            -0.015,
        )
        junction = GroundRoadArm(shapely.LineString([(135, 2), (137, 18)]), 3.4, 0.10)
        portal = BridgeApproach(
            np.asarray(ground.coords),
            False,
            True,
            (junction,),
            road=GroundRoadArm(ground, 3.4, 0.10),
        )
        tags = {"class": "busway", "brunnel": "bridge", "layer": 1, "oneway": 1}
        source = SimpleNamespace(
            height=lambda xy: xy[:, 0] * -0.012 + xy[:, 1] * 0.018,
            features=(("transportation", carried, tags),),
            viaduct_context=(),
            road_bridge_context=({}, ()),
            busway_bridge_approaches={},
        )
        extent = shapely.box(-150, -150, 150, 150)
        grid = terrain_grid(source, 150)
        ground_sections = GroundSections(*grid, source.height, ())

        def fit():
            return fit_viaduct_road_landings(
                source,
                (),
                (deck,),
                extent,
                shapely.Polygon(),
                *grid,
                ground_sections=lambda: ground_sections,
            )

        self.assertFalse(fit())
        source.busway_bridge_approaches[1, (0.12, 0)] = replace(
            portal, entry=True, exit=False
        )
        self.assertFalse(fit())
        source.busway_bridge_approaches[1, (0.12, 0)] = portal
        fitted = fit()[id(deck)]
        (landing,) = fitted.shore_approaches
        np.testing.assert_array_equal(fitted.height([[-20, 0], [0, 0]]), [6.5, 6.2])
        self.assertTrue(landing.footprint.disjoint(junction.axis))
        station = np.arange(0.01, ground.project(landing.joins[0].centroid), 0.1)
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(ground, station)
        )
        heights = landing.heights(points)
        self.assertTrue(np.isfinite(heights).all())
        self.assertLessEqual(np.max(abs(np.diff(heights))) / 0.1, 0.10001)
        seam = shapely.get_coordinates(shapely.segmentize(landing.joins[0], 0.15))
        surface = SurfaceSampler(landing.top, xy_tolerance_m=2e-6)
        np.testing.assert_allclose(
            surface.sample(seam).points_enu_m[:, 2],
            ground_sections.heights(seam),
            atol=2e-6,
        )
        [(layer, gap)] = landing.owned_axes
        self.assertEqual(layer, 1)
        self.assertAlmostEqual(gap.length, 0.12)

    def test_service_road_landing_fits_an_inferred_edge_around_an_obstacle(self):
        carried = shapely.LineString([(-50, 0), (0.3, 0)])
        ground = shapely.LineString([(0.3, 0), (125, 0)])
        outline = shapely.box(-50, -8, 0, 8)
        pavement = shapely.box(-50, -1.7, 0, 1.7)
        deck = Viaduct(
            outline,
            pavement,
            1,
            frozenset({id(carried)}),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            50.0,
            4.0,
            0.0,
            lane_space=pavement,
        )
        approach = BridgeApproach(
            np.asarray(ground.coords),
            True,
            True,
            road=GroundRoadArm(ground, 3.4, 0.17, inferred_service_width=True),
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=({}, ()),
            service_bridge_approaches={(1, (0.3, 0)): approach},
            viaduct_context=(),
            features=(
                ("transportation", carried, {"class": "service", "access": "no"}),
            ),
        )
        rail = SimpleNamespace(
            deck=deck,
            deck_bed=shapely.box(-50, 3, 0, 6),
            land_bed=shapely.box(0, 3, 120, 6),
            formation=SimpleNamespace(centreline=np.array([[0, 4.5], [120, 4.5]])),
        )
        extent = shapely.box(-135, -135, 135, 135)
        grid = terrain_grid(source, 135)
        obstacle = shapely.box(30, 1.6, 32, 4)
        fits = fit_viaduct_road_landings(
            source, (rail,), (deck,), extent, obstacle, *grid
        )
        [landing] = fits[id(deck)].shore_approaches
        self.assertGreater(landing.footprint.distance(obstacle), 0)
        self.assertTrue(landing.footprint.covers(shapely.box(25, -1.5, 35, 1.5)))
        [(layer, covered_axis)] = landing.owned_axes
        self.assertEqual(layer, 1)
        self.assertAlmostEqual(covered_axis.length, 0.3)
        np.testing.assert_allclose(landing.heights([[0.25, 0], [1.75, 0]]), 4.0)

        fixed = replace(
            approach, road=replace(approach.road, inferred_service_width=False)
        )
        source.service_bridge_approaches[1, (0.3, 0)] = fixed
        self.assertFalse(
            fit_viaduct_road_landings(source, (rail,), (deck,), extent, obstacle, *grid)
        )

        junction = tuple(
            GroundRoadArm(shapely.LineString([(125, 0), end]), 3.4, 0.17)
            for end in ((133, 0), (125, -7), (125, 5))
        )
        source.service_bridge_approaches[1, (0.3, 0)] = replace(
            approach, junction=junction
        )
        constrained = shapely.box(125.3, 3.8, 129, 5)
        fits = fit_viaduct_road_landings(
            source, (rail,), (deck,), extent, constrained, *grid
        )
        [landing] = fits[id(deck)].shore_approaches
        self.assertLess(landing.footprint.bounds[2], 127.0)
        self.assertEqual(len(landing.joins), 4)
        seam = landing.footprint.boundary.intersection(shapely.box(124.9, -2, 129, 2))
        boundary = shapely.get_coordinates(shapely.segmentize(seam, 0.25))
        inside = boundary + 1e-4 * (np.array([125.0, 0.0]) - boundary)
        np.testing.assert_allclose(landing.heights(inside), 0, atol=2e-4)

    def test_road_viaduct_keeps_its_profile_and_carriageway_in_shifted_crops(self):
        outline = shapely.box(-90, -7, 90, 7)
        bridge = {"brunnel": "bridge", "layer": 1}
        tags = bridge | {"class": "bridge", "id": 28}
        lane = shapely.LineString([(-90, 0), (90, 0)])
        road = bridge | {"class": "primary", "id": 29}
        west = shapely.LineString([(-35, -15), (-35, 15)])
        east = shapely.LineString([(45, -15), (45, 15)])
        context = (
            ("transportation", outline, tags),
            ("transportation", lane, road),
            ("transportation", west, {"class": "primary"}),
            ("transportation", east, {"class": "track"}),
        )

        def height(xy):
            return 0.02 * xy[:, 0] + 0.001 * abs(xy[:, 0])

        probes = np.array([[-35, 0], [20, 0], [45, 0]])
        (reference,) = local_viaducts(context, outline, height)
        for crop in (shapely.box(-10, -15, 55, 15), shapely.box(42, -15, 48, 15)):
            local_lane = lane.intersection(crop)
            shown = (
                ("transportation", outline.intersection(crop), tags),
                ("transportation", local_lane, road),
                context[-1],
            )
            (deck,) = local_viaducts(
                shown, crop, height, bridge_context=lambda: context
            )
            self.assertTrue(deck.footprint.equals(outline))
            self.assertIn(id(local_lane), deck.carriageways)
            np.testing.assert_allclose(deck.height(probes), reference.height(probes))
            self.assertGreaterEqual(deck.soffit(probes)[0] - height(probes)[0], 4.8)

    def test_steel_truss_uses_one_profile_with_offscreen_clearance_controls(self):
        outline = shapely.box(-80, -6, 80, 6)
        tags = {
            "class": "bridge",
            "id": 27,
            "layer": 1,
            "brunnel": "bridge",
            "bridge:structure": "truss",
            "material": "steel",
        }
        track = shapely.LineString([(-80, 0), (80, 0)])
        rail = {"class": "rail", "brunnel": "bridge", "layer": 1, "gauge": "1000"}
        lane = shapely.LineString([(-80, 3.5), (80, 3.5)])
        road = {"class": "minor", "brunnel": "bridge", "layer": 1, "oneway": 1}
        below = shapely.LineString([(-25, -15), (-25, 15)])
        context = (
            ("transportation", outline, tags),
            ("transportation", track, rail),
            ("transportation", lane, road),
            ("transportation", below, {"class": "secondary"}),
        )
        east = shapely.box(10, -20, 100, 20)
        visible = (
            ("transportation", outline.intersection(east), tags),
            ("transportation", track.intersection(east), rail),
            ("transportation", lane.intersection(east), road),
        )

        def height(xy):
            return 0.008 * xy[:, 0]

        self.assertFalse(local_viaducts(visible, east, height))
        (from_east,) = local_viaducts(
            visible, east, height, bridge_context=lambda: context
        )
        (from_west,) = local_viaducts(
            context,
            shapely.box(-100, -20, 10, 20),
            height,
            bridge_context=lambda: context,
        )
        self.assertTrue(from_east.footprint.equals(outline))
        self.assertEqual(from_east.tracks[0].recipe.gauge_m, 1.0)
        np.testing.assert_allclose(
            from_east.height([[0, 0], [80, 0]]), from_west.height([[0, 0], [80, 0]])
        )
        crossing = np.array([[-25, -5], [-25, 0], [-25, 5]])
        self.assertTrue(np.all(from_east.soffit(crossing) - height(crossing) >= 4.8))

    def test_through_truss_frames_a_stair_landing(self):
        outline = shapely.box(0, -4, 30, 4)
        landing = shapely.box(5, 3.9, 9, 6)
        deck = SimpleNamespace(
            footprint=outline,
            direction=np.array([1.0, 0.0]),
            origin=np.zeros(2),
            height=lambda xy: np.zeros(xy.shape[:-1]),
        )
        bearings = np.array([[2.0, 0.0], [28.0, 0.0]])
        for access, blocked in ((shapely.Polygon(), True), (landing, False)):
            meshes = MeshBuffers()
            draw_through_truss(
                meshes, deck, bearings, None, VEHICLE_CLEARANCE_M, SLAB_DEPTH, access
            )
            verts, faces = map(np.asarray, meshes["bridge metal"])
            steel = verts[faces]
            near = (steel[..., 2].min(axis=1) < 2.7) & (steel[..., 2].max(axis=1) > 0)
            plan = shapely.convex_hull(shapely.multipoints(steel[near, :, :2]))
            self.assertEqual(bool(shapely.intersects(plan, landing).any()), blocked)

    def test_truss_piers_follow_the_deck_across_a_lateral_shift(self):
        outline = shapely.LineString([(0, 0), (60, 0), (90, 9), (150, 9)]).buffer(
            5, cap_style="flat"
        )
        crossing = shapely.box(62, -30, 66, 30)
        deck = Viaduct(
            outline,
            outline,
            1,
            frozenset(),
            crossing,
            np.zeros(2),
            np.array([1.0, 0.0]),
            150.0,
            12.0,
            0.0,
            steel_truss=True,
        )
        columns = list(viaduct_columns(deck))
        stations = np.unique(np.round([point[0] for point, _ in columns], 6))
        self.assertGreater(stations[-1], 120)
        self.assertEqual(len(columns), 2 * len(stations))
        self.assertTrue(all(outline.covers(footing) for _, footing in columns))
        self.assertFalse(any(crossing.intersects(footing) for _, footing in columns))

    def test_tapered_truss_uses_open_bay_at_a_rail_mouth(self):
        outline = shapely.Polygon([(0, -5), (24, -0.5), (24, 5), (0, 5)])
        track = ViaductTrack(shapely.LineString([(0, 0), (24, 0)]), RailRecipe())
        upper = SimpleNamespace(
            stack_spacing=6.7,
            length=24,
            direction=np.array([1.0, 0.0]),
            origin=np.zeros(2),
            height=lambda xy: np.full(len(xy), 6.7),
        )
        lower = SimpleNamespace(
            tracks=(track,),
            shore_approaches=(),
            height=lambda xy: np.zeros(len(xy)),
        )
        meshes = MeshBuffers()
        draw_double_deck_truss(meshes, outline, upper, None, 1.0, lower=lower)
        vertices, faces = map(np.asarray, meshes["bridge metal"])
        triangles = vertices[faces]
        reach = track.axis.buffer(1.375, cap_style="square")
        heights = triangles[..., 2]
        relevant = (heights.min(axis=1) < 4.88) & (heights.max(axis=1) > 0.18)
        self.assertTrue(relevant.any())
        self.assertFalse(
            shapely.intersects(
                shapely.polygons(triangles[relevant, :, :2]), reach
            ).any()
        )

    def test_skewed_deck_edge_seats_the_rail_feet_without_losing_the_track(self):
        footprint = shapely.Polygon([(0, -5), (100.15, -5), (99.85, 5), (0, 5)])
        track = ViaductTrack(shapely.LineString([(0, 0), (100, 0)]), RailRecipe())
        deck = SimpleNamespace(
            footprint=footprint,
            tracks=(track,),
            gradient=np.zeros(2),
            deck_grade=None,
            surface_gradient=lambda _: np.zeros(2),
            height=lambda xy: np.zeros(len(xy)),
        )
        meshes = MeshBuffers()
        ballast = draw_viaduct_tracks(meshes, deck, shapely.Polygon(), None)
        rail_xy = np.asarray(meshes["rail head"][0])[:, :2]
        self.assertTrue(ballast.buffer(4e-6).covers(shapely.MultiPoint(rail_xy)))
        self.assertGreater(rail_xy[:, 0].max(), 99.9)

    def test_skewed_portal_keeps_the_end_sleeper_over_ballast(self):
        footprint = shapely.Polygon([(-0.6, -5), (24.42, -5), (24.42, 5), (0.6, 5)])
        track = ViaductTrack(shapely.LineString([(0, 0), (24.42, 0)]), RailRecipe())
        deck = SimpleNamespace(
            footprint=footprint,
            tracks=(track,),
            gradient=np.zeros(2),
            deck_grade=None,
            surface_gradient=lambda _: np.zeros(2),
            height=lambda xy: np.zeros(len(xy)),
        )
        meshes = MeshBuffers()
        ballast = draw_viaduct_tracks(meshes, deck, shapely.Polygon(), None)
        for material in ("rail head", "rail sleeper"):
            points = np.asarray(meshes[material][0])[:, :2]
            self.assertTrue(ballast.buffer(4e-6).covers(shapely.MultiPoint(points)))
            self.assertLess(points[:, 0].min(), track.recipe.sleeper_spacing_m)
        self.assertLessEqual(np.asarray(meshes["rail head"][0])[:, 0].min(), 0.12)

    def test_joined_rail_heads_cross_a_skewed_bridge_mouth_at_grade(self):
        recipe = RailRecipe(gauge_m=1.0)
        mapped = ViaductTrack(shapely.LineString([(-65, 0), (0.25, 0)]), recipe)
        carried = ViaductTrack(shapely.LineString([(-65, 0), (0, 0)]), recipe)
        ground = shapely.LineString([(0.25, 0), (240, 0)])
        deck = SimpleNamespace(
            footprint=shapely.Polygon([(-64.4, -5), (0.6, -5), (-0.6, 5), (-65.6, 5)]),
            outline_layer=1,
            tracks=(carried,),
            lane_space=shapely.Polygon(),
            walks=(),
            height=lambda xy: np.full(len(xy), 4.0),
        )
        source = SimpleNamespace(
            transport_graph=SimpleNamespace(
                portals=(
                    RoutePortal(
                        RouteNode((0, 0), ("rail", 0, "", "", False)),
                        RouteNode((0, 0), ("rail", 1, "bridge", "", False)),
                        (1, 0),
                        (-1, 0),
                        frozenset({"rail"}),
                        frozenset({"rail"}),
                    ),
                )
            ),
            metric=lambda lon, lat: np.array([[0.25, 0.0]]),
            viaduct_rail_courses={1: (mapped,)},
            surface_rail_courses=(((), ground),),
            rail_design_for=lambda axis: SimpleNamespace(track=recipe),
            viaduct_context=(),
            covered_height=lambda xy: np.zeros(len(xy)),
        )
        extent = shapely.box(-20, -10, 100, 10)
        free = shapely.Polygon()
        (landing,) = plan_viaduct_rail_landings(source, (deck,), extent, free)
        head = indexed_surface_elevations(landing.products[0][1:])
        x = np.linspace(-18, 95, 453)
        for y in (-0.536, 0.536):
            xy = np.c_[x, np.full(len(x), y)]
            z = head(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertAlmostEqual(z[0], 4 + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED)
            self.assertLess(z[-1], z[0] - 1)
            self.assertLessEqual(
                np.max(abs(np.diff(z))) / 0.25, MAXIMUM_RAIL_GRADE + 1e-6
            )
            on_land = x > 0.6
            self.assertTrue(
                landing.formation.footprint.covers(shapely.MultiPoint(xy[on_land]))
            )
        complete_extent = shapely.box(-70, -10, 100, 10)
        (whole,) = plan_viaduct_rail_landings(source, (deck,), complete_extent, free)
        head = indexed_surface_elevations(whole.products[0][1:])
        self.assertTrue(np.isfinite(head([(-64.5, -0.536), (-64.5, 0.536)])).all())
        points, _ = whole.products[0][1:]
        support = whole.deck_bed.union(whole.land_bed).buffer(4e-6)
        self.assertTrue(support.covers(shapely.MultiPoint(points[:, :2])))

        source.covered_height = lambda xy: np.maximum(
            0.0, 0.75 - 0.2 * np.abs(xy[:, 0] - 222.0)
        )
        (cut,) = plan_viaduct_rail_landings(
            source, (deck,), shapely.box(-20, -10, 245, 10), free
        )
        xy = cut.formation.centreline
        bed = cut.formation.surface.partition_heights(xy)
        excavation = source.covered_height(xy) + BALLAST_DEPTH - bed
        self.assertGreater(excavation.max(), 0.08)
        self.assertLessEqual(excavation.max(), 0.08 + BALLAST_DEPTH + 1e-6)
        self.assertAlmostEqual(bed[-1], BALLAST_DEPTH)
        self.assertLessEqual(
            np.max(np.abs(np.diff(bed)) / np.linalg.norm(np.diff(xy, axis=0), axis=1)),
            MAXIMUM_RAIL_GRADE + 1e-6,
        )

        outside = shapely.LineString([(-65, 0), (10, 0), (20, 1)])
        approach = shapely.LineString([(20, 1), (245, 1)])
        source.covered_height = lambda xy: np.zeros(len(xy))
        source.metric = lambda lon, lat: np.array([[20.0, 1.0]])
        source.viaduct_rail_courses = {1: (ViaductTrack(outside, recipe),)}
        source.surface_rail_courses = (((), approach),)
        (extended,) = plan_viaduct_rail_landings(source, (deck,), extent, free)
        centre = shapely.LineString(extended.formation.centreline)
        self.assertTrue(centre.dwithin(shapely.Point(10, 0), 2e-6))
        self.assertTrue(centre.dwithin(shapely.Point(20, 1), 2e-6))
        self.assertFalse(centre.dwithin(shapely.Point(10, 0.5), 0.1))

        alternate = shapely.LineString([(20, 1), (150, 15)])
        source.surface_rail_courses = (((), approach), ((), alternate))
        self.assertFalse(plan_viaduct_rail_landings(source, (deck,), extent, free))
        source.surface_rail_courses = (((), approach),)
        source.transport_graph.portals = ()
        self.assertFalse(plan_viaduct_rail_landings(source, (deck,), extent, free))

    def test_viaduct_track_has_one_continuous_sweep_between_two_landings(self):
        domain = ("rail", 0, "", "", False)
        nodes = (RouteNode((0, 0), domain), RouteNode((1 << 40, 0), domain))
        eastings = (-23.0, 23.0)
        positions = {
            geography(n.point): (x, 0.0) for n, x in zip(nodes, eastings, strict=True)
        }
        portals = tuple(
            RoutePortal(
                node,
                replace(node, domain=("rail", 1, "bridge", "", False)),
                (1, 0),
                (-1, 0),
                frozenset({"rail"}),
                frozenset({"rail"}),
            )
            for node in nodes
        )
        track = ViaductTrack(shapely.LineString([(-23, 0), (23, 0)]), RailRecipe())
        free = shapely.Polygon()
        deck = SimpleNamespace(
            footprint=shapely.box(-23, -4, 23, 4),
            outline_layer=1,
            tracks=(track,),
            lane_space=free,
            walks=(),
            gradient=np.array([0.008, 0.0]),
            deck_grade=None,
            height=lambda xy: 3.0 + 0.008 * np.asarray(xy)[:, 0],
        )
        source = SimpleNamespace(
            transport_graph=SimpleNamespace(portals=portals),
            metric=lambda lon, lat: np.asarray([positions[lon, lat]]),
            viaduct_rail_courses={1: (track,)},
            surface_rail_courses=(
                ((), shapely.LineString([(-200, 0), (-23, 0)])),
                ((), shapely.LineString([(23, 0), (200, 0)])),
            ),
            rail_design_for=lambda _: SimpleNamespace(track=track.recipe),
            viaduct_context=(),
            covered_height=lambda xy: np.zeros(len(xy)),
        )
        extent = shapely.box(-150, -8, 150, 8)
        landings = plan_viaduct_rail_landings(source, (deck,), extent, free)
        self.assertEqual(len(landings), 2)
        self.assertEqual(
            {landing.carried.coords[-1][0] for landing in landings}, set(eastings)
        )
        [products] = [landing.products for landing in landings if landing.products]
        head = indexed_surface_elevations(products[0][1:])
        x = np.linspace(-149, 149, 1491)
        for lateral in (-0.5, 0.5):
            xy = np.c_[x, np.full_like(x, lateral * RAIL_HEAD_SPACING_M)]
            z = head(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(abs(np.diff(z)).max() / 0.2, MAXIMUM_RAIL_GRADE + 1e-6)
        self.assertAlmostEqual(
            head([[0, RAIL_HEAD_SPACING_M / 2]])[0],
            3 + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
        )
        meshes = MeshBuffers()
        self.assertFalse(
            draw_viaduct_tracks(meshes, deck, free, extent, landings).is_empty
        )
        self.assertNotIn("rail head", meshes)
        self.assertNotIn("rail sleeper", meshes)

    def test_bridge_approach_hands_off_to_a_mapped_ground_turnout(self):
        domain = ("rail", 0, "", "", False)
        portal, switch, stem, branch = [
            RouteNode((x, y), domain) for x, y in ((0, 0), (140, 0), (190, 0), (85, 7))
        ]
        layout = (
            ((portal, switch), shapely.LineString([(0, 0), (140, 0)])),
            ((switch, stem), shapely.LineString([(140, 0), (190, 0)])),
            ((switch, branch), shapely.LineString([(140, 0), (85, 7)])),
        )
        stock = ViaductTrack(shapely.LineString([(-40, 0), (0, 0)]), RailRecipe())
        level = lambda xy: np.zeros(len(xy))
        deck = SimpleNamespace(
            footprint=shapely.box(-41, -3, 0, 3),
            outline_layer=1,
            tracks=(stock,),
            lane_space=shapely.Polygon(),
            walks=(),
            height=level,
        )
        graph = SimpleNamespace(
            rail_paths=(),
            portals=(
                RoutePortal(
                    portal,
                    RouteNode((0, 0), ("rail", 1, "bridge", "", False)),
                    (1, 0),
                    (-1, 0),
                    frozenset({"rail"}),
                    frozenset({"rail"}),
                ),
            ),
        )
        source = SimpleNamespace(
            transport_graph=graph,
            metric=lambda *_: np.array([[0.0, 0.0]]),
            viaduct_rail_courses={1: (stock,)},
            surface_rail_courses=layout,
            rail_design_for=lambda _: SimpleNamespace(track=stock.recipe),
            viaduct_context=(),
            covered_height=level,
        )
        extent = shapely.box(-60, -12, 210, 12)
        free = shapely.Polygon()
        landings = plan_viaduct_rail_landings(source, (deck,), extent, free)
        ((approach,), ((junction, hardware),)) = connect_viaduct_turnouts(
            source, landings, layout, graph, extent, free, level, (), ()
        )
        self.assertEqual(len(junction.layout.turnouts), 1)
        self.assertLess(junction.footprint.intersection(approach.land_bed).area, 1e-6)
        seam = approach.formation.open_ends[-1]
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(
                seam, np.linspace(0.1, 0.9, 17), normalized=True
            )
        )
        np.testing.assert_allclose(
            approach.formation.surface.partition_heights(xy),
            junction.surface.partition_heights(xy),
            atol=1e-6,
        )
        x = np.array([seam.centroid.x - 0.01, seam.centroid.x + 0.01])
        y = (stock.recipe.gauge_m + 0.072) / 2
        for lateral in (-y, y):
            deck_heads = indexed_surface_elevations(approach.products[0][1:])
            self.assertTrue(np.isfinite(deck_heads([[x[0], lateral]])).all())
            self.assertTrue(
                any(
                    np.isclose(
                        indexed_surface_elevations((p, f))([[x[1], lateral]]),
                        BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                    ).any()
                    for material, p, f in hardware
                    if material == "rail head" and len(f)
                )
            )
        barrier = shapely.box(138, -3, 144, 3)
        retained, rejected = connect_viaduct_turnouts(
            source, landings, layout, graph, extent, barrier, level, (), ()
        )
        self.assertFalse(rejected)
        self.assertIs(retained[0], landings[0])

        neighbour, siding = [
            RouteNode((x, y), domain) for x, y in ((42, 10), (132, 13))
        ]
        linked = (
            *layout,
            ((branch, neighbour), shapely.LineString([(85, 7), (42, 10)])),
            ((branch, siding), shapely.LineString([(85, 7), (132, 13)])),
        )
        source.surface_rail_courses = linked
        extent = shapely.box(-60, -15, 210, 20)
        _, [(compound, components)] = connect_viaduct_turnouts(
            source, landings, linked, graph, extent, free, level, (), ()
        )
        first, second = compound.layout.turnouts
        terminal = first.branch.coords[-1]
        self.assertIn(
            terminal,
            (second.main.coords[0], second.main.coords[-1], second.branch.coords[-1]),
        )
        direction = np.subtract(terminal, first.branch.coords[-2])
        direction /= np.linalg.norm(direction)
        side = direction[::-1] * [1, -1]
        xy = (
            np.asarray(terminal)
            + np.array([-0.02, 0.02])[:, None, None] * direction
            + np.array([-y, y])[None, :, None] * side
        ).reshape(-1, 2)
        _, [(fallback, _)] = connect_viaduct_turnouts(
            source,
            landings,
            linked,
            graph,
            extent,
            shapely.box(80, 4, 92, 11),
            level,
            (),
            (),
        )
        self.assertEqual(len(fallback.layout.turnouts), 1)

        parallel = shapely.LineString([(43, 11.5), (62, 10.15)])
        adjacent = (
            *linked,
            (tuple(RouteNode(xy, domain) for xy in parallel.coords), parallel),
        )
        _, [(protected, protected_components)] = connect_viaduct_turnouts(
            source, landings, adjacent, graph, extent, free, level, (), ()
        )
        self.assertEqual(len(protected.layout.turnouts), 2)
        shortened = protected.layout.turnouts[-1]
        self.assertGreater(
            shapely.Point(shortened.main.coords[0]).distance(
                shapely.Point(second.main.coords[0])
            ),
            1.0,
        )
        stock_seats = parallel.buffer(
            stock.recipe.sleeper_length_m / 2, cap_style="flat"
        )
        self.assertLess(stock_seats.intersection(protected.footprint).area, 1e-6)
        for geometry in (components, protected_components):
            rail_parts = [
                indexed_surface_elevations((points, faces))(xy)
                for material, points, faces in geometry
                if material == "rail head" and len(faces)
            ]
            np.testing.assert_allclose(
                np.max(rail_parts, axis=0),
                BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                atol=1e-6,
            )
        continuation = (
            *adjacent,
            *(
                (
                    (siding, RouteNode(point, domain)),
                    shapely.LineString([siding.point, point]),
                )
                for point in ((179, 19), (178, 24))
            ),
        )
        _, [(connected, _)] = connect_viaduct_turnouts(
            source,
            landings,
            continuation,
            graph,
            shapely.box(-60, -15, 210, 32),
            free,
            level,
            (),
            (),
        )
        self.assertEqual(len(connected.layout.turnouts), 3)
        self.assertLess(stock_seats.intersection(connected.footprint).area, 1e-6)

        intrusion = shapely.LineString([(117, 13.1), (143, 16)])
        adjacent = (
            *linked,
            (tuple(RouteNode(xy, domain) for xy in intrusion.coords), intrusion),
        )
        _, [(trimmed, _)] = connect_viaduct_turnouts(
            source, landings, adjacent, graph, extent, free, level, (), ()
        )
        self.assertEqual(len(trimmed.layout.turnouts), 2)
        stock_seats = intrusion.buffer(
            stock.recipe.sleeper_length_m / 2, cap_style="flat"
        )
        self.assertLess(stock_seats.intersection(trimmed.footprint).area, 1e-6)
        clear = trimmed.layout.turnouts[-1]
        self.assertLess(clear.main.hausdorff_distance(second.main), 1e-6)
        self.assertLess(clear.branch.length, second.branch.length)

        shoulder = shapely.LineString([(43, 12.65), (62, 11.3)])
        adjacent = (
            *linked,
            (tuple(RouteNode(xy, domain) for xy in shoulder.coords), shoulder),
        )
        _, [(narrowed, _)] = connect_viaduct_turnouts(
            source, landings, adjacent, graph, extent, free, level, (), ()
        )
        self.assertEqual(len(narrowed.layout.turnouts), 2)
        seats = shoulder.buffer(stock.recipe.sleeper_length_m / 2, cap_style="flat")
        self.assertLess(seats.intersection(narrowed.footprint).area, 1e-6)

    def test_reserved_ballast_preserves_the_recovered_parallel_track(self):
        main = shapely.LineString([(-70, 3.35), (-38, 3.35), (-26, 0), (70, 0)])
        siding = shapely.LineString([(-58, 3.35), (50, 3.35)])
        seat = 3.35 + RailRecipe().sleeper_length_m / 2 + 0.003
        adjacent_bed = shapely.box(-8, seat, 24, 7)
        tracks = plan_surface_rail(
            (),
            shapely.box(-78, -10, 78, 10),
            lambda xy: xy[:, 0] * 0.01,
            blocked=(),
            routes=(main, siding),
            reserved_beds=(adjacent_bed,),
        )
        self.assertEqual(len(tracks), 2)
        formation, hardware = tracks[1]
        self.assertLess(formation.footprint.intersection(adjacent_bed).area, 1e-6)
        heads = indexed_surface_elevations(
            next(
                (points, faces)
                for material, points, faces in hardware
                if material == "rail head"
            )
        )
        points = np.array(
            [
                (x, y)
                for x in np.arange(-10, 27, 0.2)
                for y in 3.35 + np.array([-0.5, 0.5]) * RAIL_HEAD_SPACING_M
            ]
        )
        np.testing.assert_allclose(
            heads(points),
            points[:, 0] * 0.01 + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
            atol=1e-6,
        )

    def test_sloped_deck_seats_the_projected_rail_heads_at_the_mouth(self):
        track = ViaductTrack(shapely.LineString([(0, 0), (100, 0)]), RailRecipe())
        gradient = np.array([-0.025, 0.0])
        deck = SimpleNamespace(
            footprint=shapely.box(0, -5, 100, 5),
            tracks=(track,),
            gradient=gradient,
            deck_grade=None,
            surface_gradient=lambda _: gradient,
            height=lambda xy: xy @ gradient,
        )
        meshes = MeshBuffers()
        ballast = draw_viaduct_tracks(meshes, deck, shapely.Polygon(), None)
        rail_xy = np.asarray(meshes["rail head"][0])[:, :2]
        self.assertTrue(ballast.buffer(4e-6).covers(shapely.MultiPoint(rail_xy)))
        self.assertGreater(rail_xy[:, 0].max(), 99.9)

    def test_split_ground_approach_does_not_require_clearance_under_itself(self):
        mouth = shapely.Point(0, 0)
        approach = shapely.LineString([(0, 0), (10, 0), (26, 0)])
        split = shapely.LineString([(10, 0), (40, 0)])
        crossing = shapely.LineString([(20, -12), (20, 12)])
        available = shapely.box(12, -3.5, 26, 3.5)
        rules = tuple(
            _lower_routes(
                available,
                (mouth,),
                (approach,),
                ((split, {"class": "trunk"}), (crossing, {"class": "minor"})),
            )
        )
        [(floor, clearance, _)] = rules
        self.assertTrue(floor.covers(shapely.Point(20, 0)))
        self.assertEqual(clearance, VEHICLE_CLEARANCE_M)
        self.assertFalse(floor.covers(shapely.Point(14, 0)))

    def test_shared_bridge_landing_retains_clearance_for_unjoined_roads_and_rails(self):
        junction = shapely.Point(0, 0)
        landing = shapely.box(-3, -3, 3, 3)
        connected = shapely.LineString([(-12, 0), (0, 0), (12, 0)])
        separate = shapely.LineString([(0, -12), (0, 12)])
        walk = shapely.LineString([(-12, 1), (12, 1)])
        rail = shapely.LineString([(-12, 2), (12, 2)])
        features = [
            (connected, {"class": "primary"}),
            (separate, {"class": "minor"}),
            (walk, {"class": "path"}),
            (rail, {"class": "rail"}),
        ]
        rules = tuple(
            _lower_routes(
                shapely.box(-8, -8, 8, 8),
                (),
                (),
                features,
                landings=((junction, landing),),
            )
        )
        road, crossing, path, railway = rules
        self.assertFalse(road[0].covers(junction))
        self.assertTrue(crossing[0].covers(junction))
        self.assertFalse(path[0].covers(shapely.Point(0, 1)))
        self.assertTrue(path[0].covers(shapely.Point(4, 1)))
        self.assertTrue(railway[0].covers(shapely.Point(0, 2)))
        self.assertEqual(railway[1], LOWER_CLEARANCE["rail"])

    def test_crossing_bridge_ramps_need_vehicle_clearance_across_both_lanes(self):
        def approach(bounds, elevation, grade=0.0):
            footprint = shapely.box(*bounds)
            xy = np.asarray(footprint.exterior.coords)[:-1]
            top = Mesh(
                np.c_[xy, elevation + grade * xy[:, 1]],
                np.array([[0, 1, 2], [0, 2, 3]]),
            )
            return SimpleNamespace(footprint=footprint, top=top, slab_depth=0.5)

        lower = approach((-15, -3, 15, 3), 0.0)
        bounds = (-2, -10, 2, 10)
        upper = approach(bounds, VEHICLE_CLEARANCE_M + 0.6)
        self.assertTrue(_feeders_clear(lower, upper))
        self.assertTrue(_feeders_clear(upper, lower))
        self.assertFalse(
            _feeders_clear(lower, approach(bounds, VEHICLE_CLEARANCE_M + 0.6, 0.1))
        )

    def test_ramp_keeps_ground_ties_and_clears_the_generated_rail(self):
        source, (lower, upper) = self._elevated_ramp()
        footprint = shapely.box(-210, -3, -60, 3)
        bed = shapely.box(-142, -15, -138, 15)
        head = shapely.box(-140.05, -10, -139.95, 10)
        joins = tuple(shapely.LineString([(end, -3), (end, 3)]) for end in (-210, -60))
        axis = shapely.LineString([(-210, 0), (-60, 0)])
        top = patch_mesh(footprint, lambda xy: np.full(len(xy), 6.0), np.zeros(2), 3.0)
        rail = patch_mesh(head, lambda xy: np.full(len(xy), 1.5), np.zeros(2), 3.0)
        feeder = BridgeFeeder(
            footprint,
            footprint,
            shapely.Polygon(),
            joins,
            top,
            close_surface(top, 0.5),
            np.empty((0, 4, 3)),
            source_layer=3,
            source_axis=axis,
            supports=((np.array([-140, 0]), bed),),
            slab_depth=0.5,
            seed=top,
            axes=(axis,),
            grades=np.array([0.1]),
            lower_routes=(),
        )
        upper = replace(upper, shore_approaches=(feeder,))
        formations = (
            (
                SimpleNamespace(footprint=bed),
                (("rail head", rail.vertices, rail.triangles),),
            ),
        )
        revisions, unresolved = fit_feeders_over_rails(
            source, (lower, upper), formations, *terrain_grid(source, 265)
        )
        self.assertFalse(unresolved)
        (revised,) = revisions[id(upper)].shore_approaches
        self.assertFalse(revised.supports)
        np.testing.assert_allclose(
            revised.heights([[-210, 0], [-60, 0]]), 6.0, atol=2e-6
        )
        xy = np.c_[np.full(19, -140), np.linspace(-3, 3, 19)]
        self.assertGreaterEqual(revised.soffit(xy).min() - 1.5, LOWER_CLEARANCE["rail"])

    @staticmethod
    def _elevated_ramp(crossing=None):
        mouth = (-50, 0)
        terminal = (-220, 0)
        travel = {"class": "primary", "oneway": 1}
        bridge = {"brunnel": "bridge"}
        ramp = shapely.LineString([mouth, terminal])
        ground = shapely.LineString([terminal, (-290, 0)])
        approach = BridgeApproach(np.asarray(ground.coords), False, True)
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(
            height=height,
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            road_bridge_ramps={
                (3, mouth): MappedBridgeRamp(
                    np.asarray(ramp.coords), 1, approach, False, True
                )
            },
            road_bridge_context=({(1, terminal): approach}, [(ground, travel)]),
            features=[
                ("water", shapely.box(-20, -60, 125, 60), {"class": "river"}),
                (
                    "transportation",
                    shapely.box(-50, -12, 120, 12),
                    bridge | {"class": "bridge", "layer": 2},
                ),
                (
                    "transportation",
                    shapely.LineString([(125, 0), mouth]),
                    bridge | travel | {"layer": 2},
                ),
                (
                    "transportation",
                    shapely.LineString([(125, 0), mouth]),
                    bridge | travel | {"layer": 3},
                ),
                ("transportation", ramp, bridge | travel | {"layer": 1}),
                ("transportation", ground, travel),
            ],
        )
        if crossing is not None:
            source.features.append(("transportation", crossing, travel))
            source.road_bridge_context[1].append((crossing, travel))
        extent = shapely.box(-265, -265, 265, 265)
        return source, local_viaducts(source.features, extent, height)

    def test_elevated_ramp_owns_the_surface_between_the_upper_deck_and_ground(self):
        source, (lower, upper) = self._elevated_ramp()
        world = assemble(source, 265, (lower, upper))
        for x in (-125, -190):
            heights = support_height(world["road"], (x, 0))
            self.assertGreater(heights.min(), 0.05)
            self.assertLess(heights.max(), upper.elevation)
        self.assertAlmostEqual(
            support_height(world["road"], (-225, 0)).max(), 0.0, delta=0.1
        )
        at_mouth = support_height(world["road"], (-50.5, 0))
        self.assertAlmostEqual(at_mouth.max(), upper.elevation, delta=0.051)
        self.assertAlmostEqual(support_height(world["road"], (-246, 0)).max(), 0.0)
        rail = indexed_surface_elevations(world["bridge metal"])
        xy = np.array([[-125.0, -1.67], [-125.0, 1.67]])
        asphalt = indexed_surface_elevations(world["road"])(xy)
        np.testing.assert_allclose(rail(xy) - asphalt, 1.05, atol=0.05)
        asphalt = indexed_surface_elevations(world["road"])
        markings = indexed_surface_elevations(world["pavement paint"])
        stations = np.array([-190.0, -125.0, -50.25, -49.75])
        for side in (-1, 1):
            xy = np.c_[stations, np.full(len(stations), side * 1.55)]
            np.testing.assert_allclose(markings(xy), asphalt(xy) + 0.008, atol=1e-6)
        stations = np.arange(-252.0, -30.0, 0.25)
        step = APPROACH_SLOPE_SAMPLE_M
        for lateral in (-1.5, 0.0, 1.5):
            xy = np.c_[stations, np.full(len(stations), lateral)]
            separation = np.array([[-step, 0.0], [0.0, 0.0], [step, 0.0]])
            z = asphalt((xy[:, None, :] + separation).reshape(-1, 2)).reshape(-1, 3)
            curvature = np.diff(z, n=2, axis=1) / step**2
            self.assertLessEqual(np.abs(curvature).max(), GRADE_CHANGE_PER_M + 1e-6)

    def test_shallow_bridge_ramp_preserves_the_road_clearance_below(self):
        crossing = shapely.LineString([(-185, -45), (-185, 45)])
        source, (lower, upper) = self._elevated_ramp(crossing)
        source.features.append(
            (
                "transportation",
                shapely.box(-220, -4, -50, 4),
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            )
        )
        world = assemble(source, 265, (lower, upper))
        self.assertFalse(world.architecture.road_crossing_gaps)
        levels = support_height(world["road"], (-185, 0))
        soffit = support_height(world["bridge deck"], (-185, 0)).min()
        self.assertEqual(len(np.unique(levels.round(5))), 2)
        self.assertAlmostEqual(levels.min(), 0.0, delta=0.05)
        self.assertAlmostEqual(levels.max() - soffit, 0.5, places=5)
        self.assertGreaterEqual(soffit - levels.min(), VEHICLE_CLEARANCE_M)
        xy = np.array([[-185.0, -1.67], [-185.0, 1.67]])
        girders = indexed_surface_elevations(world["bridge metal"])(xy)
        asphalt = indexed_surface_elevations(world["road"])(xy)
        np.testing.assert_allclose(girders - asphalt, 1.05, atol=0.05)

    def test_short_ground_contact_still_constrains_the_ramp_bend(self):
        width = 4.0
        course = shapely.LineString([(-3, 0), (12, 0)])
        contact = shapely.LineString([(0, -width / 2), (0, width / 2)])
        surface = patch_mesh(
            shapely.box(0, -width / 2, 12, width / 2),
            lambda xy: 0.08 * xy[:, 0],
            np.zeros(2),
            2.0,
        )
        samples = tuple(
            fixed_join_curvature(
                course,
                contact,
                (0, 0),
                width,
                surface,
                lambda xy: np.zeros(len(xy)),
                lambda _: True,
            )
        )
        self.assertGreater(len(samples), 1)
        for rows, bias in samples:
            grade_change = rows @ surface.vertices[:, 2] + bias
            self.assertAlmostEqual(grade_change.max(), 0.04)

    def test_stacked_road_joins_land_without_blocking_a_lower_cross_street(self):
        span = shapely.box(-80, -14, 100, 14)
        mouth = (-80.2, 0)
        approach = shapely.LineString([(-200, 0), mouth])
        transverse = shapely.LineString([(-65, -40), (-65, 40)])
        road = {"class": "primary", "oneway": 1}
        lower_way = shapely.LineString([mouth, (100, 0)])
        upper_way = shapely.LineString([(-80, 0), (100, 0)])
        bridge = {"brunnel": "bridge"}
        ground = lambda xy: np.zeros(len(xy))
        context = [(approach, road), (transverse, road)]
        source = SimpleNamespace(
            height=ground,
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            road_bridge_context=(
                {(2, mouth): BridgeApproach(np.array([mouth, (-200, 0)]), True, False)},
                context,
            ),
            features=[
                ("water", shapely.box(-20, -70, 110, 70), {"class": "river"}),
                ("transportation", span, bridge | {"class": "bridge", "layer": 2}),
                ("transportation", lower_way, bridge | road | {"layer": 2}),
                ("transportation", upper_way, bridge | road | {"layer": 3}),
                *(("transportation", shape, tags) for shape, tags in context),
            ],
        )
        decks = local_viaducts(
            source.features, shapely.box(-190, -190, 190, 190), ground
        )
        world = assemble(source, 190, decks)
        self.assertFalse(world.architecture.road_deck_end_gaps)
        samples = [
            support_height(world["road"], (x, 0)).min()
            for x in (-176, -174, -140, -100, -81, -79)
        ]
        self.assertAlmostEqual(samples[0], 0.0)
        self.assertGreater(samples[2], 0.0)
        self.assertLess(abs(samples[4] - samples[5]), 0.2)
        crossing = support_height(world["road"], (-65, 0))
        self.assertAlmostEqual(crossing.min(), 0.0)
        slab = support_height(world["bridge deck"], (-65, 0))
        self.assertGreaterEqual(slab[slab > 0].min(), VEHICLE_CLEARANCE_M - 1e-6)

    def test_relayered_shore_road_and_cycleway_reach_their_ground_routes(self):
        mouth = (52, -2)
        terminal = (145, -2)
        lower_road = shapely.LineString([(-100, -2), mouth])
        relay = shapely.LineString([mouth, terminal])
        ground_road = shapely.LineString([terminal, (258, -2)])
        crossing = shapely.LineString([(91, -32), (91, 32)])
        road = {"class": "primary", "oneway": 1}
        cycleway = {"class": "path", "subclass": "cycleway", "foot": "no"}
        bridge = {"brunnel": "bridge"}
        contact = BridgeApproach(np.asarray(ground_road.coords), False, True)
        cycle_mouth, cycle_portal = (52, 8), (190, 8)
        cycle_ramp = shapely.LineString([cycle_mouth, cycle_portal])
        ground_cycleway = shapely.LineString([cycle_portal, (258, 8)])
        cycle_contact = BridgeApproach(np.asarray(ground_cycleway.coords), True, True)
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(
            height=height,
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            road_bridge_context=(
                {(1, terminal): contact},
                [(ground_road, road), (crossing, road), (ground_cycleway, cycleway)],
            ),
            road_bridge_ramps={
                (2, mouth): MappedBridgeRamp(
                    np.asarray(relay.coords), 1, contact, False, True
                )
            },
            active_bridge_ramps={
                "bicycle": {
                    (2, cycle_mouth): MappedBridgeRamp(
                        np.asarray(cycle_ramp.coords), 1, cycle_contact, True, True
                    )
                }
            },
            features=[
                ("water", shapely.box(-95, -45, 0, 45), {"class": "river"}),
                (
                    "transportation",
                    shapely.box(-100, -12, 250, 12),
                    bridge | {"class": "bridge", "layer": 2},
                ),
                ("transportation", lower_road, bridge | road | {"layer": 2}),
                ("transportation", relay, bridge | road | {"layer": 1}),
                (
                    "transportation",
                    shapely.LineString([(-100, -2), (250, -2)]),
                    bridge | road | {"layer": 3},
                ),
                ("transportation", ground_road, road),
                ("transportation", crossing, road),
                (
                    "transportation",
                    shapely.LineString([(-100, 8), cycle_mouth]),
                    bridge | cycleway | {"layer": 2},
                ),
                ("transportation", cycle_ramp, bridge | cycleway | {"layer": 1}),
                ("transportation", ground_cycleway, cycleway),
            ],
        )
        lower, upper = local_viaducts(
            source.features, shapely.box(-265, -265, 265, 265), height
        )
        world = assemble(source, 260, (lower, upper))
        at_crossing = np.unique(support_height(world["road"], (91, -2)).round(5))
        self.assertEqual(len(at_crossing), 3)
        self.assertGreaterEqual(
            at_crossing[1] - at_crossing[0] - SLAB_DEPTH, VEHICLE_CLEARANCE_M
        )
        self.assertLess(at_crossing[1], upper.elevation)
        self.assertAlmostEqual(support_height(world["road"], (215, -2)).min(), 0.0)
        paving = indexed_surface_elevations(world["paving"])
        points = np.column_stack((np.arange(141, 249), np.full(108, 8)))
        profile = paving(points)
        self.assertTrue(np.isfinite(profile).all())
        self.assertTrue(np.all(abs(np.diff(profile)) <= 0.08001))
        self.assertGreater(profile[0], 0.05)
        for x in np.linspace(cycle_portal[0] - 0.25, cycle_portal[0] + 0.25, 11):
            guards = support_height(world["bridge metal"], (x, cycle_portal[1]))
            self.assertFalse(
                np.any((guards > profile[49]) & (guards < profile[49] + 2.7))
            )
        ground_cycle = support_height(world["sidewalk"], (257, 8))
        self.assertAlmostEqual(ground_cycle.max(), 0.0, delta=0.04)

    def test_dry_view_connects_stacked_cycleway_to_its_direct_ground_portal(self):
        span = shapely.box(-30, -12, 180, 12)
        bridge = {"brunnel": "bridge", "layer": 2}
        road = {"class": "primary"}
        cycleway = {"class": "path", "subclass": "cycleway", "width": "2.4"}
        road_mouth, cycle_mouth = (-30, -3), (-30, 8)
        ground_road = shapely.LineString([road_mouth, (-150, -3)])
        ground_cycle = shapely.LineString([cycle_mouth, (-150, 8)])
        lower_road = shapely.LineString([road_mouth, (180, -3)])
        lower_cycle = shapely.LineString([cycle_mouth, (180, 8)])
        features = [
            ("transportation", span, bridge | {"class": "bridge", "id": 1}),
            ("transportation", lower_road, bridge | road),
            ("transportation", lower_road, bridge | road | {"layer": 3}),
            ("transportation", lower_cycle, bridge | cycleway),
            ("transportation", ground_road, road),
            ("transportation", ground_cycle, cycleway),
        ]
        water = ("water", shapely.box(120, -40, 181, 40), {"class": "river"})
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(
            height=height,
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            road_bridge_context=(
                {
                    (2, road_mouth): BridgeApproach(
                        np.asarray(ground_road.coords), True, True
                    )
                },
                [(ground_road, road), (ground_cycle, cycleway)],
            ),
            active_bridge_approaches={
                "bicycle": {
                    (2, cycle_mouth): BridgeApproach(
                        np.asarray(ground_cycle.coords), True, True
                    )
                }
            },
            features=features,
        )
        extent = shapely.box(-100, -100, 100, 100)
        decks = local_viaducts(
            features, extent, height, bridge_context=lambda: (*features, water)
        )
        world = assemble(source, 100, decks)
        ground = indexed_surface_elevations(world["sidewalk"])
        deck = indexed_surface_elevations(world["paving"])
        stations = np.arange(-98.0, 90.25, 0.25)
        for y in (7.05, 8.0, 8.95):
            points = np.c_[stations, np.full(len(stations), y)]
            profile = np.maximum(ground(points), deck(points))
            self.assertTrue(np.isfinite(profile).all())
            self.assertLessEqual(abs(np.diff(profile)).max(), 0.08 * 0.25 + 1e-6)
            self.assertAlmostEqual(profile[0], 0.0)
            self.assertGreater(deck([[0, y]])[0], 0.1)

    def test_transverse_tower_keeps_both_deck_envelopes_open(self):
        span = shapely.box(-45, -15, 45, 15)
        tower = shapely.box(-2.5, -14.5, 2.5, 14.5)
        house = shapely.box(12, 6, 18, 14)
        bridge = {"brunnel": "bridge", "layer": 2}
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(
            height=height,
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            features=[
                ("water", shapely.box(-50, -40, 50, 40), {"class": "river"}),
                ("transportation", span, bridge | {"class": "bridge"}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-52, 0), (52, 0)]),
                        bridge | {"class": "primary", "layer": level},
                    )
                    for level in (2, 3)
                ),
                ("building", tower, {"render_height": 40}),
                ("building", house, {"render_height": 13}),
            ],
        )
        extent = shapely.box(-40, -40, 40, 40)
        lower, upper = local_viaducts(source.features, extent, height)
        world = assemble(source, 40, (lower, upper))
        for x in (-2, 0, 2):
            np.testing.assert_allclose(
                np.unique(support_height(world["road"], (x, 0)).round(8)),
                [lower.elevation, upper.elevation],
            )
            soffits = support_height(world["bridge deck"], (x, 0))
            self.assertAlmostEqual(
                min(z for z in soffits if z > upper.elevation) - upper.elevation,
                VEHICLE_CLEARANCE_M,
            )
            self.assertEqual(
                indexed_surface_elevations(world["bridge deck"])(np.array([[x, 13.0]]))[
                    0
                ],
                40.5,
            )
        self.assertAlmostEqual(
            support_height(world["roof ballast"], (15, 10)).max(),
            13.5 - FLAT_ROOF_DEPTH_M,
        )

    def test_truss_connects_mapped_towers_outside_the_render_crop(self):
        span = shapely.box(-45, -15, 45, 15)
        bridge = {"brunnel": "bridge", "layer": 2}
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(
            height=height,
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            features=[
                ("water", shapely.box(-55, -40, 55, 40), {"class": "river"}),
                ("transportation", span, bridge | {"class": "bridge"}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-52, 0), (52, 0)]),
                        bridge | {"class": "primary", "layer": level},
                    )
                    for level in (2, 3)
                ),
                *(
                    (
                        "building",
                        shapely.box(x - 2.5, -14.5, x + 2.5, 14.5),
                        {"render_height": 50},
                    )
                    for x in (-30, 30)
                ),
            ],
        )
        decks = local_viaducts(source.features, shapely.box(-40, -40, 40, 40), height)
        lower, upper = decks
        world = assemble(source, 22, decks)
        for x in (-10, 10):
            road = support_height(world["road"], (x, 0))
            np.testing.assert_allclose(
                np.unique(road.round(8)), [lower.elevation, upper.elevation]
            )
            steel = support_height(world["bridge metal"], (x, 0))
            structure = steel[steel > upper.elevation]
            self.assertGreater(len(structure), 0)
            self.assertGreaterEqual(
                structure.min() - upper.elevation, VEHICLE_CLEARANCE_M
            )

    def test_stacked_crossing_joins_mapped_fragments_at_the_dry_approach(self):
        span = shapely.box(-40, -10, 80, 10)
        approach = shapely.box(-115, -20, -35, 20)
        outline = {"class": "bridge", "brunnel": "bridge", "id": 1, "layer": 2}
        road = {"class": "minor", "brunnel": "bridge"}
        routes = [
            (
                "transportation",
                shapely.LineString([(-115, 0), (80, 0)]),
                road | {"layer": level},
            )
            for level in (2, 3)
        ]
        features = [
            ("water", shapely.box(0, -50, 50, 50), {"class": "river"}),
            ("transportation", span, outline),
            (
                "transportation",
                shapely.LineString([(20, -50), (20, 50)]),
                {"class": "ferry"},
            ),
            *routes,
            (
                "transportation",
                shapely.LineString([(-110, 4), (-45, 4)]),
                road | {"layer": 1},
            ),
            (
                "transportation",
                shapely.LineString([(-110, 7), (-45, 7)]),
                {
                    "class": "transit",
                    "subclass": "subway",
                    "brunnel": "bridge",
                    "layer": 2,
                },
            ),
        ]
        extent = shapely.box(-130, -50, 90, 50)
        height = lambda xy: np.zeros(len(xy))
        base = local_viaducts(features, extent, height)
        joined = local_viaducts(
            [*features, ("transportation", approach, outline)], extent, height
        )
        self.assertEqual([deck.outline_layer for deck in joined], [2, 3])
        self.assertFalse(joined[0].tracks)
        points = np.array([[-55.0, 0.0], [-39.0, 0.0], [20.0, 0.0]])
        for original, continuous in zip(base, joined, strict=True):
            self.assertTrue(continuous.footprint.equals(span.union(approach)))
            self.assertTrue(continuous.pavement.covers(shapely.LineString(points)))
            np.testing.assert_allclose(continuous.height(points), original.elevation)

    def test_stacked_profile_remains_at_same_height_from_dry_and_wet_views(self):
        outline = shapely.box(-80, -8, 100, 8)
        bridge = {"class": "bridge", "brunnel": "bridge", "id": 19, "layer": 2}
        context = [
            ("transportation", outline, bridge),
            ("water", shapely.box(-60, -25, -15, 25), {"class": "river"}),
            (
                "transportation",
                shapely.LineString([(-35, -24), (-35, 24)]),
                {"class": "ferry"},
            ),
            *(
                (
                    "transportation",
                    shapely.LineString([(-80, 0), (100, 0)]),
                    {"class": "primary", "brunnel": "bridge", "layer": level},
                )
                for level in (2, 3)
            ),
        ]
        height = lambda xy: np.full(len(xy), 3.0)
        samples = np.array([[0, 0], [8, 0]])
        profiles = []
        for extent in (shapely.box(-70, -20, 10, 20), shapely.box(-8, -20, 90, 20)):
            visible = [
                (name, geometry.intersection(extent), tags)
                for name, geometry, tags in context
                if geometry.intersects(extent)
            ]
            decks = local_viaducts(
                visible, extent, height, bridge_context=lambda: context
            )
            lower, upper = decks
            meshes = MeshBuffers()
            for deck in decks:
                self.assertTrue(deck.footprint.equals(outline))
                [source] = [
                    id(g)
                    for _, g, t in visible
                    if t["class"] == "primary" and t["layer"] == deck.outline_layer
                ]
                self.assertEqual(deck.carriageways, {source})
                draw_viaduct(meshes, deck, height, extent=extent)
            self.assertGreaterEqual(lower.soffit([[-35, 0]])[0] - 3, 16)
            np.testing.assert_allclose(
                support_height(meshes["road"], samples[0]),
                [lower.elevation, upper.elevation],
            )
            profiles.append([deck.height(samples) for deck in decks])
        np.testing.assert_array_equal(*profiles)

    def test_overlapping_mapped_water_decks_keep_road_rail_and_ferry_envelopes(self):
        outline = shapely.box(-50, -10, 50, 10)
        road = {"class": "minor", "brunnel": "bridge", "oneway": 1}
        tracks = {
            "class": "transit",
            "subclass": "subway",
            "brunnel": "bridge",
            "layer": 2,
        }
        line = lambda y: shapely.LineString([(-55, y), (55, y)])
        ferry = shapely.LineString([(0, -40), (0, 40)])
        source = SimpleNamespace(
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=metres_at(0.0),
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("water", shapely.box(-60, -42, 60, 42), {"class": "ocean"}),
                (
                    "transportation",
                    outline,
                    {"class": "bridge", "brunnel": "bridge", "layer": 2},
                ),
                ("transportation", ferry, {"class": "ferry"}),
                ("transportation", line(0), tracks),
                *(
                    ("transportation", line(y), road | {"layer": level})
                    for y in (-4, 4)
                    for level in (2, 3)
                ),
            ],
        )
        extent = shapely.box(-30, -30, 30, 30)
        lower, upper = local_viaducts(source.features, extent, source.height)
        self.assertEqual((lower.outline_layer, upper.outline_layer), (2, 3))
        self.assertEqual(len(lower.tracks), 1)
        world = assemble(source, 30, (lower, upper))
        for x in (-20.0, 0.0, 20.0):
            self.assertGreaterEqual(
                lower.soffit(np.array([[x, 0.0]]))[0], outline.area / lower.length
            )
            np.testing.assert_allclose(
                np.unique(support_height(world["road"], (x, 4)).round(8)),
                [lower.elevation, upper.elevation],
            )
            rail = support_height(world["rail head"], (x, 0.7535)).max()
            self.assertGreaterEqual(upper.soffit(np.array([[x, 0.0]]))[0] - rail, 5.4)
        steel = np.asarray(world["bridge metal"][0])
        self.assertTrue(
            np.any(
                (steel[:, 2] > lower.elevation + 2.0) & (steel[:, 2] < upper.elevation)
            )
        )

    def test_mapped_side_stair_opens_the_guard_only_after_a_deck_fit(self):
        outline = shapely.box(-20, -4, 20, 4)
        bridge = {"brunnel": "bridge", "layer": 1}
        steps = {"class": "path", "subclass": "steps", "surface": "paved"}
        features = [
            ("transportation", outline, bridge | {"class": "bridge"}),
            (
                "transportation",
                shapely.LineString([(-25, 0), (25, 0)]),
                bridge | {"class": "minor"},
            ),
            (
                "transportation",
                shapely.LineString([(-25, -3.1), (25, -3.1)]),
                bridge | {"class": "path", "subclass": "footway"},
            ),
            (
                "transportation",
                shapely.LineString([(12, -11), (12, 11)]),
                {"class": "minor"},
            ),
            (
                "transportation",
                shapely.LineString([(-5, -24), (-5, -2.8)]),
                steps,
            ),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        extent = shapely.box(-29, -29, 29, 29)
        decks = local_viaducts(source.features, extent, source.height)
        (deck,) = decks
        mesh = assemble(source, 29, decks)
        (access,) = mesh.architecture.viaduct_stairs
        heights = access.flight.heights
        self.assertLessEqual(np.diff(heights).max(), 0.20)
        self.assertLessEqual(np.count_nonzero(np.diff(heights)), 36)
        self.assertEqual(access.flight.ports[0].elevation, 0.0)
        mouth = np.linspace(*np.asarray(access.mouth_edge.coords), num=11)[1:-1]
        np.testing.assert_allclose(
            indexed_surface_elevations(mesh[access.flight.material])(mouth),
            deck.height(mouth),
        )
        guard = indexed_surface_elevations(mesh["bridge metal"])
        self.assertTrue(np.isneginf(guard(np.array([[-5, -3.92]])))[0])
        self.assertAlmostEqual(guard(np.array([[-7, -3.92]]))[0], heights[-1] + 1.05)
        features[-1] = (
            "transportation",
            shapely.LineString([(-5, -24), (-5, -4.5)]),
            steps,
        )
        detached = assemble(source, 29, decks)
        self.assertFalse(detached.architecture.viaduct_stairs)
        guard = indexed_surface_elevations(detached["bridge metal"])
        self.assertAlmostEqual(guard(np.array([[-5, -3.92]]))[0], heights[-1] + 1.05)
        features[-1] = (
            "transportation",
            shapely.LineString([(-5, -24), (-5, -2.8)]),
            steps,
        )
        features.append(
            (
                "transportation",
                shapely.LineString([(-5, -2.8), (-8, 3)]),
                {"class": "path", "subclass": "footway"},
            )
        )
        self.assertFalse(assemble(source, 29, decks).architecture.viaduct_stairs)

    def test_guards_follow_stepped_edges_and_leave_connected_mouths_open(self):
        outline = shapely.Polygon(
            [(-15, -5), (0, -5), (0, -7), (7, -7), (7, -5), (15, -5), (15, 5), (-15, 5)]
        )
        bridge = {"brunnel": "bridge", "layer": 1}
        features = [
            ("transportation", outline, bridge | {"class": "bridge"}),
            (
                "transportation",
                shapely.LineString([(-18, 0), (18, 0)]),
                bridge | {"class": "secondary"},
            ),
            (
                "transportation",
                shapely.LineString([(2, -12), (2, 12)]),
                {"class": "minor"},
            ),
        ]
        ground = lambda xy: np.zeros(len(xy))
        [deck] = local_viaducts(features, shapely.box(-20, -20, 20, 20), ground)
        approach = SimpleNamespace(
            span=deck,
            mouth_edge=shapely.LineString([(-5, 5), (-3, 5)]),
            deck_contact=shapely.box(-5, 4, -3, 5),
        )
        mesh = MeshBuffers()
        draw_viaduct(mesh, deck, ground, (approach,))
        guard = indexed_surface_elevations(mesh["bridge metal"])
        defended = np.array(
            [[0.08, -6], [0.08, -4.92], [0.08, -6.92], [6.92, -6], [0, 4.92]]
        )
        np.testing.assert_allclose(guard(defended), deck.height(defended) + 1.05)
        openings = np.array([[-14.92, 0], [14.92, 0], [-4, 4.92]])
        self.assertTrue(np.isneginf(guard(openings)).all())

    def test_dry_deck_only_assigns_carriageways_on_its_mapped_layer(self):
        outline = shapely.box(-28, -8, 28, 8)
        main = shapely.LineString([(-30, -3), (30, -3)])
        stacked = shapely.LineString([(-30, 3), (30, 3)])
        crossing = shapely.LineString([(0, -14), (0, 14)])
        bridge = {"brunnel": "bridge"}
        features = [
            ("transportation", outline, bridge | {"class": "bridge", "layer": 2}),
            ("transportation", main, bridge | {"class": "secondary", "layer": 2}),
            ("transportation", stacked, bridge | {"class": "secondary", "layer": 1}),
            ("transportation", crossing, {"class": "minor"}),
        ]
        [deck] = local_viaducts(
            features, outline.buffer(10), lambda xy: np.zeros(len(xy))
        )
        self.assertEqual(deck.carriageways, {id(main)})
        self.assertTrue(deck.pavement.covers(shapely.Point(3, -3)))
        self.assertFalse(deck.pavement.covers(shapely.Point(3, 3)))
        features[0] = (
            "transportation",
            outline,
            bridge | {"class": "bridge", "layer": 3},
        )
        self.assertFalse(
            local_viaducts(features, outline.buffer(10), lambda xy: np.zeros(len(xy)))
        )

    def test_short_carriageway_connector_seats_a_mapped_landing(self):
        outline = shapely.box(-30, -6, 30, 6)
        main = shapely.LineString([(-30, 0), (25, 0)])
        connector = shapely.MultiLineString([[(25, 0), (28, 0)], [(24, 8), (27, 8)]])
        landing = shapely.LineString([(28, 0), (48, 0)])
        separate = shapely.LineString([(27, 8), (45, 8)])
        crossing = shapely.LineString([(0, -12), (0, 12)])
        tags = {"class": "secondary", "oneway": 1}
        bridge = tags | {"layer": 1, "brunnel": "bridge"}
        lower = [
            (landing, tags),
            (separate, tags),
            (crossing, {"class": "minor"}),
        ]

        def height(xy):
            x, y = xy.T
            return np.where(
                (x > 29) & (abs(y) < 2), 20, np.where((x > 27) & (y > 4), 2, 0)
            )

        deck = fit_viaduct(
            outline,
            1,
            [(main, bridge), (connector, bridge)],
            lower,
            shapely.Polygon(),
            height,
        )
        self.assertEqual(deck.carriageways, {id(main), id(connector)})
        self.assertTrue(deck.pavement.covers(shapely.Point(27, 0)))
        self.assertTrue(deck.lower_routes.covers(shapely.Point(29, 0)))
        self.assertAlmostEqual(deck.soffit(np.array([[29, 5]]))[0], 2 + 4.8 + 0.15)

        reverse = shapely.reverse(connector)
        deck = fit_viaduct(
            outline,
            1,
            [(main, bridge), (reverse, bridge)],
            lower,
            shapely.Polygon(),
            height,
        )
        self.assertEqual(deck.carriageways, {id(main)})
        self.assertTrue(deck.soffit(np.array([[29, 0]]))[0] > 24)

    def test_shared_road_deck_carries_rail_without_narrowing_the_lanes(self):
        outline = shapely.box(-44, -8, 44, 8)
        bridge = {"brunnel": "bridge", "layer": 1}
        rail = bridge | {"class": "rail", "subclass": "rail", "gauge": 1000}
        roads = bridge | {"class": "minor", "oneway": 1}
        paths = bridge | {"class": "path", "subclass": "footway"}
        axis = lambda start, stop, y: shapely.LineString([(start, y), (stop, y)])
        shapes = [
            (
                outline,
                bridge
                | {
                    "class": "bridge",
                    "id": 19,
                    "bridge:structure": "truss",
                    "material": "steel",
                },
            ),
            (axis(-48, 48, 0), rail),
            (axis(-21, 44, 0.03), rail),
            *((axis(-48, 48, y), roads) for y in (-2.9, 2.9)),
            *((axis(-48, 48, y), paths) for y in (-5.5, 5.5)),
            (shapely.LineString([(0, -15), (0, 15)]), {"class": "minor"}),
        ]
        source = SimpleNamespace(
            features=[("transportation", geometry, tags) for geometry, tags in shapes],
            height=lambda xy: 0.02 * xy[:, 0],
        )
        extent = shapely.box(-38, -38, 38, 38)
        [deck] = local_viaducts(source.features, extent, source.height)
        self.assertTrue(deck.steel_truss)
        self.assertEqual(len(deck.tracks), 1)
        self.assertEqual(deck.tracks[0].recipe.gauge_m, 1.0)
        world = assemble(source, 38, [deck])
        stations = np.linspace(-37, 37, 41)
        expected = lambda xy: deck.height(xy) + BALLAST_DEPTH
        bed = indexed_surface_elevations(world["rail ballast"])
        strip = lambda y: np.c_[stations, np.full(len(stations), y)]
        np.testing.assert_allclose(bed(strip(0)), expected(strip(0)), atol=3e-6)
        head = indexed_surface_elevations(world["rail head"])
        rise = RAIL_TOP_ABOVE_BED * np.sqrt(1 + deck.grade**2)
        for y in (-0.536, 0.536):
            np.testing.assert_allclose(
                head(strip(y)), expected(strip(y)) + rise, atol=3e-6
            )
        road = indexed_surface_elevations(world["road"])
        for y in (-4.26, -1.54, 1.54, 4.26):
            np.testing.assert_allclose(road(strip(y)), deck.height(strip(y)), atol=3e-6)
        paving = indexed_surface_elevations(world["paving"])
        for y in (-5.5, 5.5):
            np.testing.assert_allclose(
                paving(strip(y)), deck.height(strip(y)), atol=3e-6
            )
        metal = np.asarray(world["bridge metal"][0])[world["bridge metal"][1]]
        height = metal[..., 2] - deck.height(metal[..., :2])
        clearance = carried_clearance(deck.tracks)
        self.assertTrue(np.any(height.min(axis=1) > clearance))
        near = (height.min(axis=1) < clearance) & (height.max(axis=1) > 0)
        projection = shapely.convex_hull(shapely.multipoints(metal[near, :, :2]))
        self.assertFalse(
            shapely.intersects(projection, shapely.box(-38, -6, 38, 6)).any()
        )

    def test_outline_only_deck_and_unfitted_upper_walk_keep_the_rail_clear(self):
        footprint = shapely.box(-40, -8, 40, 8)
        rail = shapely.LineString([(0, -29), (0, 29)])
        walk = shapely.LineString([(-47, 0), (47, 0)])
        features = [
            (
                "transportation",
                footprint,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            ("transportation", rail, {"class": "rail", "subclass": "rail"}),
            (
                "transportation",
                walk,
                {
                    "class": "path",
                    "subclass": "footway",
                    "brunnel": "bridge",
                    "layer": 2,
                },
            ),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: 0.012 * xy[:, 1])
        [deck] = local_viaducts(features, shapely.box(-55, -55, 55, 55), source.height)
        self.assertGreater(deck.cross_grade, 0.005)
        self.assertLessEqual(np.linalg.norm(deck.gradient), 0.02 + 1e-7)
        supports = list(viaduct_columns(deck))
        self.assertTrue(supports)
        self.assertTrue(
            all(not base.intersects(deck.lower_routes) for _, base in supports)
        )

        world = assemble(source, 55, [deck])
        stations = np.linspace(-28, 28, 113)
        xy = np.c_[stations * 0, stations]
        ballast = indexed_surface_elevations(world["rail ballast"])(xy)
        self.assertTrue(np.isfinite(ballast).all())
        clearance = deck.soffit(xy) - ballast - RAIL_TOP_ABOVE_BED
        self.assertGreaterEqual(clearance.min(), LOWER_CLEARANCE["rail"])
        sidewalk = indexed_surface_elevations(world["sidewalk"])
        self.assertFalse(np.isfinite(sidewalk([[0, 0]])[0]))
        self.assertTrue(np.isfinite(sidewalk([[44, 0]])[0]))

    def test_lower_clearance_keeps_crossing_area_at_a_tangent_track(self):
        footprint = shapely.box(-40, -8, 40, 8)
        tracks = shapely.MultiLineString(
            [
                [(0, -20), (0, 20)],
                [(42, -20), (42, 20)],
            ]
        )
        features = [
            (
                "transportation",
                footprint,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            (
                "transportation",
                shapely.LineString([(-40, 0), (40, 0)]),
                {"class": "secondary", "brunnel": "bridge", "layer": 1},
            ),
            ("transportation", tracks, {"class": "rail", "subclass": "rail"}),
        ]
        [deck] = local_viaducts(
            features, shapely.box(-60, -60, 60, 60), lambda xy: np.zeros(len(xy))
        )
        self.assertTrue(deck.lower_routes.equals(shapely.box(-2, -8, 2, 8)))
        self.assertGreaterEqual(
            deck.soffit(np.zeros((1, 2)))[0], LOWER_CLEARANCE["rail"]
        )

    def test_outline_only_deck_carries_the_adjacent_level_rail_aligned_with_its_span(
        self,
    ):
        footprint = shapely.box(-40, -8, 40, 8)
        across = shapely.LineString([(0, -29), (0, 29)])
        along = shapely.LineString([(-53, 0), (53, 0)])
        rail = {"class": "rail", "subclass": "rail"}
        elevated = rail | {"brunnel": "bridge", "layer": 1}
        features = [
            (
                "transportation",
                footprint,
                {"class": "bridge", "brunnel": "bridge", "layer": 2},
            ),
            ("transportation", across, rail),
            ("transportation", across, elevated),
            ("transportation", along, elevated),
        ]
        extent = shapely.box(-60, -60, 60, 60)
        [deck] = local_viaducts(features, extent, lambda xy: np.zeros(len(xy)))
        [track] = deck.tracks
        self.assertTrue(track.axis.equals(along.intersection(footprint)))
        self.assertEqual(
            track.terminal_layer(track.axis.coords[0], deck.outline_layer), 1
        )
        self.assertGreaterEqual(deck.soffit([[0, 0]])[0], LOWER_CLEARANCE["rail"])
        meshes = MeshBuffers()
        draw_viaduct_tracks(meshes, deck, shapely.Polygon(), extent)
        head = indexed_surface_elevations(meshes["rail head"])
        gauge = track.recipe.gauge_m / 2 + 0.035
        stations = np.arange(-38, 39)
        for lateral in (-gauge, gauge):
            xy = np.c_[stations, np.full(len(stations), lateral)]
            self.assertTrue(np.isfinite(head(xy)).all())

    def test_rail_under_a_road_deck_keeps_headroom_and_its_surface_approaches(self):
        footprint = shapely.box(-40, -8, 40, 8)
        rail = shapely.LineString([(0, -58), (0, 58)])
        features = [
            (
                "transportation",
                footprint,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            (
                "transportation",
                shapely.LineString([(-40, 0), (40, 0)]),
                {"class": "secondary", "brunnel": "bridge", "layer": 1},
            ),
            (
                "transportation",
                shapely.LineString([(-40, 3), (40, 3)]),
                {
                    "class": "path",
                    "subclass": "footway",
                    "brunnel": "bridge",
                    "layer": 1,
                },
            ),
            ("transportation", rail, {"class": "rail", "subclass": "rail"}),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        [deck] = local_viaducts(features, shapely.box(-61, -61, 61, 61), source.height)
        world = assemble(source, 61, [deck])
        ballast = indexed_surface_elevations(world["rail ballast"])
        stations = np.linspace(-57, 57, 229)
        xy = np.column_stack((np.zeros_like(stations), stations))
        z = ballast(xy)
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(np.max(abs(np.diff(z))) / 0.5, MAXIMUM_RAIL_GRADE + 1e-6)
        under = np.abs(stations) <= 8
        headroom = deck.soffit(xy[under]) - z[under] - RAIL_TOP_ABOVE_BED
        self.assertGreaterEqual(headroom.min(), LOWER_CLEARANCE["rail"] - 1e-6)
        walk_sample = np.array([[0, 3]])
        walk = indexed_surface_elevations(world["paving"])
        np.testing.assert_allclose(walk(walk_sample), deck.height(walk_sample))
        if "sidewalk" in world:
            sidewalk = indexed_surface_elevations(world["sidewalk"])
            self.assertFalse(np.isfinite(sidewalk(walk_sample)).any())
        for _, support in viaduct_columns(deck):
            self.assertFalse(
                np.isfinite(ballast([[support.centroid.x, support.centroid.y]])[0])
            )

        low = replace(deck, elevation=SLAB_DEPTH + 3)
        blocked = assemble(source, 61, [low])
        sample = indexed_surface_elevations(blocked["rail ballast"])
        self.assertTrue(np.isfinite(sample(np.array([[0, -25], [0, 25]]))).all())
        self.assertFalse(np.isfinite(sample(np.array([[0, 0]]))[0]))

    def test_parallel_tracks_with_overlapping_ballast_both_pass_under_the_road(self):
        centres = [-1.24, 1.24]
        features = [
            (
                "transportation",
                shapely.box(-40, -8, 40, 8),
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            (
                "transportation",
                shapely.LineString([(-40, 0), (40, 0)]),
                {"class": "secondary", "brunnel": "bridge", "layer": 1},
            ),
            *(
                (
                    "transportation",
                    shapely.LineString([(x, -55), (x, 55)]),
                    {"class": "rail", "subclass": "rail"},
                )
                for x in centres
            ),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: 0.01 * xy[:, 1])
        [deck] = local_viaducts(features, shapely.box(-61, -61, 61, 61), source.height)
        world = assemble(source, 61, [deck])
        ballast = indexed_surface_elevations(world["rail ballast"])
        stations = np.linspace(-54, 54, 217)
        rail_vertices, rail_faces = world["rail head"]
        rail_xy = np.asarray(rail_vertices)[rail_faces, :2]
        heads = shapely.union_all(shapely.polygons(rail_xy), grid_size=1e-6)
        for x in centres:
            xy = np.c_[np.full(len(stations), x), stations]
            z = ballast(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(
                np.abs(np.diff(z)).max() / 0.5, MAXIMUM_RAIL_GRADE + 1e-6
            )
            under = np.abs(stations) <= 8
            headroom = deck.soffit(xy[under]) - z[under] - RAIL_TOP_ABOVE_BED
            self.assertGreaterEqual(headroom.min(), LOWER_CLEARANCE["rail"] - 1e-6)
            for side in (-1, 1):
                head_x = x + side * RAIL_HEAD_SPACING_M / 2
                self.assertTrue(shapely.intersects_xy(heads, head_x, stations).all())
        self.assertTrue(np.isfinite(ballast(np.array([[0, 0]]))[0]))
        self.assertFalse(shapely.intersects_xy(heads, 0.0, stations).any())

    def test_shared_deck_carries_both_motorway_lanes_above_crossing_road(self):
        outline = shapely.box(-40, -8, 40, 8)
        lanes = [shapely.LineString([(-40, y), (40, y)]) for y in [-3.8, 3.8]]
        crossing = shapely.LineString([(0, -12), (0, 12)])
        features = [
            (
                "transportation",
                outline,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            *[
                (
                    "transportation",
                    lane,
                    {"class": "motorway", "brunnel": "bridge", "layer": 2},
                )
                for lane in lanes
            ],
            ("transportation", crossing, {"class": "minor"}),
        ]

        def ground(points):
            return 0.02 * points[:, 0]

        [deck] = local_viaducts(features, shapely.box(-25, -25, 25, 25), ground)
        self.assertEqual(deck.outline_layer, 1)
        self.assertEqual(deck.carriageways, {id(lane) for lane in lanes})
        self.assertAlmostEqual(deck.grade, 0.02)
        sample = np.array([[0, -8], [0, 0], [0, 8]])
        np.testing.assert_allclose(
            deck.height(sample) - SLAB_DEPTH - ground(sample), 4.95
        )
        self.assertTrue(deck.lower_routes.covers(shapely.Point(0, 0)))

        meshes = MeshBuffers()
        draw_viaduct(meshes, deck, ground)
        projected = []
        for name in ("bridge deck", "road"):
            vertices, triangles = meshes[name]
            faces = np.asarray(vertices)[triangles]
            xy = faces[:, :, :2]
            raised = np.isclose(
                faces[:, :, 2], deck.height(xy.reshape(-1, 2)).reshape(-1, 3)
            ).all(axis=1)
            projected.extend(shapely.polygons(xy[raised]))
        self.assertAlmostEqual(shapely.union_all(projected).area, outline.area)
        self.assertAlmostEqual(shapely.area(projected).sum(), outline.area)
