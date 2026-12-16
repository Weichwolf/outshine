import unittest
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.building_clearances import (
    BuildingClearances,
    bridge_clearances,
)
from outshine.architecture.transport.bridge_alley_access import alley_closures
from outshine.architecture.transport.bridge_approaches import (
    BridgeApproach,
    GroundRoadArm,
    mapped_approaches,
    mapped_carriageway_approaches,
)
from outshine.architecture.transport.bridge_ground_crossings import (
    GroundCrossings,
    GroundRoadContact,
)
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridge_lane_alignment import separate_bridge_lane
from outshine.architecture.transport.bridge_lane_layout import DASH_M, DASH_PITCH_M
from outshine.architecture.transport.bridge_seats import fit_bridge_seat
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.ground_road_transfers import GroundRoadTransfers
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import (
    sample_profile,
    triangle_weights,
)
from outshine.architecture.transport.profile_floor import pack_profile_floor
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED, RailRecipe
from outshine.architecture.transport.rail_parameters import TRAM_GRADE_LIMIT
from outshine.architecture.transport.rail_tunnels import RailTunnel
from outshine.architecture.transport.road_bridge_coupling import fit_coupled_bridgeheads
from outshine.architecture.transport.road_bridge_networks import (
    RoadBridgeNetwork,
    _approach_contacts,
    _bridge_edge_paint,
    _fit_crossing_alternatives,
    _fit_high_side_spans,
    _fit_network,
    _network_top,
    _solve_bridge_surface,
    draw_road_bridge_network,
    fit_bridge_surface,
    fit_remaining_road_crossings,
    network_dry_supports,
    plan_road_bridge_networks,
)
from outshine.architecture.transport.road_bridge_rail import RoadBridgeRailClearances
from outshine.architecture.transport.road_bridge_terrain import (
    SideRoadReservations,
    fit_side_road_aprons,
)
from outshine.architecture.transport.road_bridges import (
    BridgeGround,
    LowerRouteIndex,
    _lower_routes,
    _maximum_mesh_heights,
    plan_road_bridges,
    unjoined_road_deck_ends,
    unresolved_road_crossings,
)
from outshine.architecture.transport.road_deck_connection import (
    FittedRoadConnection,
    RoadFeeder,
    cut_road_deck_terminal,
    fit_road_between_decks,
    fit_road_between_ground_ports,
    fit_road_deck_connection,
    fit_road_span,
    ground_port_stations,
    grounded_ramp_layouts,
    plan_road_span,
    reframe_fitted_span,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.road_guards import GUARD_HEIGHT_M, draw_road_guards
from outshine.architecture.transport.road_surface_constraints import (
    _axis_grade_change,
    bridge_surface_problem,
)
from outshine.architecture.transport.road_tunnels import LINING_DEPTH, TerrainTunnel
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
    route_graph,
)
from outshine.architecture.transport.route_portals import route_portals
from outshine.architecture.transport.route_tiles import WORLD_CELLS, geography
from outshine.architecture.transport.service_underpasses import fit_service_underpass
from outshine.architecture.transport.shared_carriageway_decks import (
    BridgeLayout,
    shared_bridgeheads,
    shared_carriageway_deck,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
)
from outshine.architecture.transport.viaducts import Viaduct, local_viaducts
from outshine.contracts import Mesh
from outshine.geometry.geodesy import LocalMetricFrame, metres_at
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    indexed_surface_elevations,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice, terrain_grid
from outshine.water.water_bed import bed_contact_height
from outshine.water.water_surface import WaterBody
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from scipy.optimize import linprog
from scipy.sparse import csr_matrix
from shapely.affinity import translate
from shapely.ops import substring

from lib.tests.reference.test_route_graph import WEST, layer, way


def branching_bridge_scene(span=80, ground_cells=250):
    street = {"class": "secondary", "width": 7.0}
    elevated = street | {"brunnel": "bridge", "layer": 1}
    rows = (
        way(1, [(1900, 2000), (2100, 2000)], elevated),
        way(2, [(1900, 2000), (1820, 2080)], elevated),
        way(3, [(2100, 2000), (2100, 2080)], elevated | {"oneway": 1}),
        way(4, [(1900 - ground_cells, 2000), (1900, 2000)], street),
        way(5, [(2100, 2000), (2100 + ground_cells, 2000)], street),
    )
    original = route_graph({WEST: layer(*rows, extent=4096)})
    nodes = {path.source[1]: path.nodes for path in original.paths}
    origin = np.asarray(geography(nodes[1][0].point))
    end = np.asarray(geography(nodes[1][-1].point))
    scale = span / (end[0] - origin[0])

    def project(lon, lat):
        return (np.column_stack((lon, lat)) - origin) * scale + [-span / 2, 0]

    def scene(ways):
        graph = route_graph({WEST: layer(*ways, extent=4096)})
        features = tuple(
            (
                "transportation",
                shapely.LineString(
                    project(*np.asarray([geography(n.point) for n in p.nodes]).T)
                ),
                dict(p.attributes.tags) | {"id": p.source[1]},
            )
            for p in graph.paths
        ) + (
            (
                "transportation",
                shapely.LineString([(0, -35), (0, 35)]),
                {"class": "rail"},
            ),
        )
        ground = tuple(
            (axis, tags) for _, axis, tags in features if not tags.get("brunnel")
        )
        return SimpleNamespace(
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=np.array([111319.0, 110550.0]),
            height=lambda xy: np.zeros(len(xy)),
            optimize_bridge_surfaces=False,
            features=features,
            metric=project,
            road_bridge_graph=graph,
            road_bridge_context=(mapped_approaches(graph, project), ground),
            road_clearance_index=LowerRouteIndex(ground),
        )

    return rows, scene


def street_trams_on_branching_bridge(source, half_span):
    trams, ground_axes = [], []
    offsets = (-3.1, 2.55)
    rail_tags = {"class": "transit", "subclass": "tram"}
    for y in offsets:
        span = shapely.LineString([(-half_span, y), (half_span, y)])
        trams.append(
            ("transportation", span, rail_tags | {"brunnel": "bridge", "layer": 1})
        )
        for a, b in ((-200, -half_span), (half_span, 200)):
            lead = shapely.LineString([(a, y), (b, y)])
            ground_axes.append(lead)
            trams.append(("transportation", lead, rail_tags))
    source.features += tuple(trams)
    source.tram_bridge_context = tuple(trams)
    source.street_tram_lines = tuple(ground_axes)
    contacts, ground = source.road_bridge_context
    ground += tuple((axis, rail_tags) for axis in ground_axes)
    source.road_bridge_context = contacts, ground
    source.road_clearance_index = LowerRouteIndex(ground)

    return offsets


class RoadBridgeTest(unittest.TestCase):
    def test_span_cuts_end_on_the_ground_approach_segments(self):
        approach = shapely.LineString([(0, 0), (2, 3), (4, 5)])
        axis = shapely.LineString([*approach.coords, (14, 8)])
        far = substring(axis.reverse(), 0, 2)
        expected = route_area(approach, 7.5).union(route_area(far, 7.5))
        for course, lengths in (
            (axis, (approach.length, 2)),
            (axis.reverse(), (2, approach.length)),
        ):
            layout = plan_road_span(course, 3.75, lengths)
            self.assertLess(layout.cuts.symmetric_difference(expected).area, 1e-9)

    def test_ground_port_search_uses_a_supported_gentle_approach(self):
        axis = shapely.LineString([(0, 0), (50, 0)])

        def height(xy):
            return 0.16 * np.maximum(xy[:, 0] - 25, 0)

        vertices, quads = lattice([0, 25, 50], [-3, 3], height)
        surface = Mesh(vertices, terrain_triangles(quads))
        stations = ground_port_stations(axis, 4, surface, 0.07)
        self.assertTrue(stations)
        self.assertEqual((min(stations), max(stations)), (6, 25))
        refined = ground_port_stations(axis, 4, surface, 0.07, refine_start=True)
        self.assertEqual(refined[:9], tuple(range(14, 5, -1)))
        self.assertEqual((min(refined), max(refined)), (6, 25))

        vertices, quads = lattice([0, 25, 50], [-1, 1], height)
        narrow = Mesh(vertices, terrain_triangles(quads))
        self.assertEqual(ground_port_stations(axis, 4, narrow, 0.07), ())
        self.assertEqual(
            ground_port_stations(axis, 4, narrow, 0.07, refine_start=True), ()
        )

    def test_ground_port_search_preserves_the_bridgehead_crossfall_limit(self):
        axis = shapely.LineString([(0, 0), (40, 0)])
        for crossfall, expected in ((0.14, True), (0.15, False)):
            with self.subTest(crossfall=crossfall):
                vertices, quads = lattice(
                    [0, 40], [-3, 3], lambda xy, slope=crossfall: xy[:, 1] * slope
                )
                pavement = Mesh(vertices, terrain_triangles(quads))
                self.assertEqual(
                    bool(ground_port_stations(axis, 4, pavement, 0.07)), expected
                )

    def test_span_keeps_a_long_sampled_alignment(self):
        east = np.linspace(0, 680, 206)
        axis = shapely.LineString(np.c_[east, np.sin(east / 90)])
        layout = plan_road_span(axis, 3.75, (26, 74))
        self.assertIsNotNone(layout)
        self.assertEqual(layout.axes, (axis,))
        self.assertEqual(len(layout.ground_edges), 2)

        too_long = shapely.LineString([(0, 0), (910, 0)])
        too_many_vertices = shapely.LineString(
            np.c_[np.linspace(0, 680, 513), np.zeros(513)]
        )
        for invalid in (too_long, too_many_vertices):
            self.assertIsNone(plan_road_span(invalid, 3.75, (26, 74)))

    def test_grounded_ramp_accepts_duplicate_observations_of_one_directed_lane(self):
        axis = shapely.LineString([(30, 0), (-30, 0)])
        tags = {"id": 7, "class": "motorway", "ramp": 1, "oneway": -1}
        deck = SimpleNamespace(
            carriageways=frozenset({1, 2}),
            outline_layer=1,
            walks=(),
            tracks=(),
            prescribed_profile=False,
            shore_approaches=(),
            steel_truss=False,
            stayed_spans=(),
            stack_spacing=None,
        )
        approaches = {
            (1, (-30, 0)): BridgeApproach(np.array([[-30, 0], [-120, 0]]), True, False),
            (1, (30, 0)): BridgeApproach(np.array([[30, 0], [120, 0]]), False, True),
        }
        area = shapely.box(-130, -10, 130, 10)
        rows = {1: (axis, tags), 2: (shapely.LineString(axis.coords), tags.copy())}
        plans = tuple(grounded_ramp_layouts(deck, rows, approaches, area))
        self.assertTrue(plans)
        self.assertTrue(all(plan.axes[0].coords[0][0] < -30 for plan, _ in plans))
        self.assertTrue(all(plan.axes[0].coords[-1][0] > 30 for plan, _ in plans))
        rows[2] = axis, tags | {"id": 8}
        self.assertFalse(tuple(grounded_ramp_layouts(deck, rows, approaches, area)))

    def test_span_connects_one_ground_port_to_two_decks_with_an_independent_inlet(self):
        east_area = shapely.box(110, -8, 140, 8)
        north_area = shapely.box(77, 40, 96, 62)
        east, north = (
            SimpleNamespace(
                outline_id=identity,
                outline_layer=1,
                pavement=area,
                footprint=area,
            )
            for identity, area in ((10, east_area), (11, north_area))
        )
        main = shapely.LineString([(0, 0), (55, 0), (120, 0)])
        branch = RoadFeeder(
            shapely.LineString([(87, 50), (87, 25), (55, 0)]), deck=north
        )
        inlet = RoadFeeder(
            shapely.LineString([(109, 32), (87, 25)]), 8, receiving_axis=1
        )
        layout = plan_road_span(
            main, 3.75, (12, 0), feeders=(branch, inlet), deck_ends=(None, east)
        )
        self.assertIsNotNone(layout)
        self.assertEqual(len(layout.axes), 3)
        self.assertEqual(layout.axes[0].coords[-1], (110, 0))
        self.assertEqual(layout.axes[1].coords[0], (87, 40))
        self.assertEqual(tuple(deck for deck, _ in layout.deck_joins), (east, north))
        self.assertEqual(len(layout.ground_edges), 2)
        self.assertEqual(layout.footprint.intersection(east_area).area, 0)
        self.assertEqual(layout.footprint.intersection(north_area).area, 0)
        self.assertIsNone(plan_road_span(main, 3.75, (12, 0)))
        self.assertIsNone(plan_road_span(main, 3.75, (12, 5), deck_ends=(None, east)))

    def test_ground_span_joins_a_feeder_from_an_existing_deck(self):
        zero = lambda xy: np.zeros(len(xy))
        ground = BridgeGround(
            SimpleNamespace(height=zero),
            *lattice(np.arange(-10, 141, 5), [-30, 30], zero),
        )
        axis = shapely.LineString([(0, 0), (130, 0)])
        feeder = shapely.LineString([(26, 18), (38, 18), (66, 3), (88, 0)])
        pavement = shapely.box(22, 12, 36, 24)
        deck = SimpleNamespace(
            outline_id=40,
            outline_layer=2,
            pavement=pavement,
            footprint=pavement,
            height=lambda xy: np.ones(len(xy)),
        )
        layout = plan_road_span(
            axis, 3.75, (22, 20), feeders=(RoadFeeder(feeder, deck=deck),)
        )
        self.assertIsNotNone(layout)
        self.assertEqual(len(layout.axes), 2)
        self.assertEqual(len(layout.ground_edges), 2)
        self.assertEqual(len(layout.deck_joins), 1)
        self.assertIsNone(
            plan_road_span(
                axis,
                3.75,
                (22, 20),
                feeders=(RoadFeeder(translate(feeder, yoff=1), deck=deck),),
            )
        )
        result = fit_road_span(
            layout,
            {"class": "motorway", "width": 3.75},
            ground,
            zero,
            cut_depth_m=0,
            occupied=shapely.Polygon(),
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.contacts[0].outline_id, 40)
        self.assertAlmostEqual(float(result.road.height([[36, 18]])[0]), 1.0)
        self.assertTrue(np.isfinite(result.road.height([[88, 0]])[0]))

        anchor, shifted = (
            LocalMetricFrame(lat, lon, datum, tuple(metres_at(lat)))
            for lat, lon, datum in ((-27.44, 153.03, 4.0), (-27.4397, 153.0302, 6.0))
        )
        moved = reframe_fitted_span(result, anchor, shifted)
        points = result.road.top.vertices
        lon, lat = (points[:, :2] / anchor.metres + [anchor.lon, anchor.lat]).T
        np.testing.assert_allclose(
            moved.road.top.vertices,
            np.c_[
                shifted.metric(lon, lat), points[:, 2] + anchor.datum - shifted.datum
            ],
            atol=1e-8,
            rtol=0,
        )
        self.assertEqual(moved.road.carriageways, frozenset(map(id, moved.road.axes)))
        self.assertEqual(moved.contacts[0].outline_id, result.contacts[0].outline_id)
        self.assertTrue(moved.road.deck_seams[0].equals(moved.contacts[0].edge))

    def test_ground_span_reuses_the_pavement_crown_and_rejects_a_missing_strip(self):
        crown = lambda xy: 0.08 - 0.025 * abs(xy[:, 1] + 0.35)
        zero = lambda xy: np.zeros(len(xy))
        ground = BridgeGround(
            SimpleNamespace(height=zero),
            *lattice(np.arange(-10, 91, 5), [-10, 10], zero),
        )
        vertices, quads = lattice([-10, 2, 78, 90], [-4, -0.35, 0.3, 4], crown)
        faces = terrain_triangles(quads)
        axis = shapely.LineString([(0, 0), (80, 0)])
        layout = plan_road_span(axis, 3.75, (15, 15))
        tags = {"class": "motorway", "width": 3.75}
        options = {"cut_depth_m": 0, "occupied": shapely.Polygon()}
        result = fit_road_span(
            layout, tags, ground, zero, ground_pavement=Mesh(vertices, faces), **options
        )
        self.assertIsNotNone(result)
        sample = np.array([[0, -0.35], [0, 0.5], [80, -0.35], [80, 0.5]])
        np.testing.assert_allclose(result.road.height(sample), crown(sample), atol=2e-6)

        outside_gap = abs(vertices[faces][:, :, 1].mean(axis=1)) > 0.3
        self.assertIsNone(
            fit_road_span(
                layout,
                tags,
                ground,
                zero,
                ground_pavement=Mesh(vertices, faces[outside_gap]),
                **options,
            )
        )

    def test_road_span_can_merge_into_another_feeder(self):
        axis = shapely.LineString([(0, 0), (140, 0)])
        north = shapely.LineString([(0, 35), (82, 15), (106, 0)])
        west = shapely.LineString([(15, 57), (41, 25)])
        first = RoadFeeder(north, 12)
        second = RoadFeeder(west, 12, receiving_axis=1)
        self.assertIsNone(plan_road_span(axis, 3.75, (15, 15), feeders=(second, first)))
        self.assertIsNone(
            plan_road_span(
                axis, 3.75, (15, 15), feeders=(first, replace(second, receiving_axis=0))
            )
        )
        layout = plan_road_span(axis, 3.75, (15, 15), feeders=(first, second))
        self.assertIsNotNone(layout)
        self.assertEqual(layout.axes, (axis, north, west))
        self.assertEqual(len(layout.ground_edges), 4)
        zero = lambda xy: np.zeros(len(xy))
        ground = BridgeGround(
            SimpleNamespace(height=zero),
            *lattice(np.arange(-10, 151, 5), [-10, 65], zero),
        )
        result = fit_road_span(
            layout,
            {"class": "motorway", "width": 3.75},
            ground,
            zero,
            cut_depth_m=0,
            occupied=shapely.Polygon(),
        )
        self.assertIsNotNone(result)
        self.assertTrue(np.isfinite(result.road.height([[41, 25], [106, 0]])).all())

    def test_ground_ports_fit_between_overlapping_clearance_surfaces(self):
        zero = lambda xy: np.zeros(len(xy))
        ground = BridgeGround(
            SimpleNamespace(height=zero),
            *lattice(np.arange(-10, 131, 5), [-25, 25], zero),
        )
        axis = shapely.LineString([(0, 0), (120, 0)])
        crossing = shapely.box(40, -6, 48, 6)
        xy = np.asarray(crossing.exterior.coords)[:4]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        water = Mesh(np.c_[xy, np.full(4, -4.8)], faces)
        soffit = Mesh(np.c_[xy, np.full(4, 6.8)], faces)
        options = {
            "cut_lengths_m": (48, 20),
            "cut_depth_m": 0,
            "occupied": shapely.Polygon(),
            "upper": ((soffit, crossing, 4.8),),
        }
        tags = {"class": "motorway", "width": 3.75}
        result = fit_road_between_ground_ports(
            axis,
            tags,
            ground,
            zero,
            channel=iter(((water, crossing, 5.0),)),
            **options,
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.contacts, ())
        self.assertEqual(result.road.ground_pavement.intersection(crossing).area, 0)
        self.assertEqual(
            result.road.pier_exclusions.intersection(crossing).area, 8 * 3.75
        )
        self.assertGreaterEqual(result.road.height([[44, 0]])[0], 1.2 - 1e-6)
        middle = fit_road_between_ground_ports(
            axis, tags, ground, zero, lower=((water, crossing, 5.0),), **options
        )
        self.assertIsNotNone(middle)
        top = middle.road.top
        probes, road, _ = surface_overlay(top, soffit, crossing)
        elevations = face_height(top, road, probes)
        self.assertGreater(len(probes), 0)
        self.assertGreaterEqual(float(elevations.min()), -4.8 + 5.0 + SLAB_DEPTH - 1e-6)
        self.assertLessEqual(float(elevations.max()), 6.8 - 4.8 + 1e-6)
        too_low = Mesh(np.c_[xy, np.full(4, 5.2)], faces)
        options["upper"] = ((too_low, crossing, 4.8),)
        self.assertIsNone(
            fit_road_between_ground_ports(
                axis, tags, ground, zero, lower=((water, crossing, 5.0),), **options
            )
        )

    def test_deck_terminal_cut_keeps_the_adjacent_carriageway(self):
        west, east = shapely.box(0, -3, 30, 3), shapely.box(0, 7, 30, 13)
        footprint = shapely.union_all([west, east, shapely.box(0, -3, 5, 13)])
        columns = tuple(
            (point, shapely.Point(point).buffer(0.6))
            for point in [(10, 0), (25, 0), (25, 10)]
        )
        deck = Viaduct(
            footprint=footprint,
            pavement=footprint,
            outline_layer=2,
            carriageways=frozenset({1, 2}),
            lower_routes=shapely.Polygon(),
            origin=np.zeros(2),
            direction=np.array([1.0, 0.0]),
            length=30,
            elevation=8.0,
            grade=0.06,
            outline_id=50,
            lane_space=footprint,
            road_paint=shapely.LineString([(0, 0), (30, 0)]),
            supports=columns,
        )
        adjacent = shapely.LineString([(0, 10), (30, 10)]).buffer(2)
        terminal = cut_road_deck_terminal(
            deck, (20, 0), (1, 0), shapely.Point(25, 0), adjacent
        )
        self.assertIsNotNone(terminal)
        self.assertEqual(terminal.edge.length, 6.0)
        self.assertTrue(terminal.retired.equals(shapely.box(20, -3, 30, 3)))
        self.assertTrue(terminal.deck.footprint.covers(east))
        self.assertEqual(terminal.deck.supports, (columns[0], columns[2]))
        self.assertEqual(terminal.deck.road_paint.length, 20.0)
        self.assertIsNone(
            cut_road_deck_terminal(
                deck, (20, 0), (1, 0), shapely.Point(25, 0), columns[1][1]
            )
        )

    def test_road_between_decks_fits_contacts_across_different_source_layers(self):
        zero = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(height=zero)
        ground = BridgeGround(source, *lattice(np.arange(-20, 141, 5), [-25, 25], zero))

        def deck(identifier, layer, area, elevation):
            return SimpleNamespace(
                outline_id=identifier,
                outline_layer=layer,
                footprint=area,
                pavement=area,
                height=lambda xy: np.full(len(xy), elevation),
            )

        left = deck(40, 3, shapely.box(-10, -6, 10, 6), 6.0)
        right = deck(40, 1, shapely.box(100, -6, 130, 6), 7.5)
        axis = shapely.LineString([(0, 0), (120, 0)])
        crossing = shapely.box(50, -6, 54, 6)
        points = np.asarray(crossing.exterior.coords)[:4]
        mesh = Mesh(np.c_[points, np.zeros(4)], np.array([[0, 1, 2], [0, 2, 3]]))
        tags = {"class": "motorway", "width": 3.75}
        occupied = shapely.Polygon()
        result = fit_road_between_decks(
            axis,
            tags,
            left,
            right,
            ground,
            occupied=occupied,
            lower=((mesh, crossing, 4.8),),
            upper=(
                (Mesh(mesh.vertices + [0, 0, 12.0], mesh.triangles), crossing, 4.8),
            ),
        )
        self.assertIsNotNone(result)
        first, second = result.contacts
        self.assertEqual((first.outline_id, first.outline_layer), (40, 3))
        self.assertEqual((second.outline_id, second.outline_layer), (40, 1))
        self.assertTrue(second.matches_deck(right))
        self.assertFalse(second.matches_deck(deck(40, 3, right.footprint, 12.0)))
        self.assertTrue(first.pavement.covers(shapely.Point(0, 0)))
        self.assertTrue(second.pavement.covers(shapely.Point(120, 0)))
        self.assertEqual(result.road.footprint.intersection(left.footprint).area, 0)
        self.assertEqual(result.road.footprint.intersection(right.footprint).area, 0)
        np.testing.assert_allclose(
            result.road.height([[10, 0], [100, 0]]), [6.0, 7.5], atol=1e-6
        )
        high = deck(40, 3, left.footprint, 18.0)
        self.assertIsNone(
            fit_road_between_decks(axis, tags, high, right, ground, occupied=occupied)
        )
        self.assertIsNone(
            fit_road_between_decks(
                axis,
                tags,
                left,
                right,
                ground,
                occupied=occupied,
                lower=((mesh, crossing, 20),),
            )
        )

    def test_ground_ramp_passes_under_one_deck_region_and_seats_at_the_other(self):
        zero = lambda xy: np.zeros(len(xy))
        ground = BridgeGround(
            SimpleNamespace(height=zero),
            *lattice(np.arange(-10, 141, 5), [-20, 20], zero),
        )
        overhead = shapely.box(-10, -5, 16, 5)
        seat = shapely.box(100, -5, 135, 5)
        deck = SimpleNamespace(
            outline_id=50,
            outline_layer=2,
            footprint=shapely.union_all([overhead, seat]),
            pavement=seat,
            height=lambda xy: np.full(len(xy), 7.0),
            soffit=lambda xy: np.full(len(xy), 6.0),
        )
        axis = shapely.LineString([(0, 0), (120, 0)])
        args = (axis, {"class": "primary", "width": 3.5}, deck, ground, zero)
        options = {"cut_length_m": 20, "cut_depth_m": 1, "occupied": shapely.Polygon()}
        connection = fit_road_deck_connection(*args, **options)
        self.assertIsNotNone(connection)
        (contact,) = connection.contacts
        self.assertTrue(contact.matches_deck(deck))
        self.assertTrue(contact.pavement.disjoint(overhead))
        self.assertTrue(connection.road.footprint.covers(shapely.Point(9, 0)))
        self.assertLessEqual(connection.road.height([[9, 0]])[0], 1.2 + 1e-6)
        deck.soffit = lambda xy: np.full(len(xy), 4.5)
        self.assertIsNone(fit_road_deck_connection(*args, **options))

    def test_ground_ramp_keeps_the_breakpoints_of_emitted_pavement(self):
        zero = lambda xy: np.zeros(len(xy))

        def crown(xy):
            return -0.012 * np.abs(xy[:, 1] - 0.3)

        ground = BridgeGround(
            SimpleNamespace(height=zero),
            *lattice(np.arange(-10, 141, 5), [-20, 20], zero),
        )
        native, faces = lattice([-10, -0.5e-6], [-4, 0.3, 4], crown)
        deck_area = shapely.box(100, -5, 135, 5)
        deck = SimpleNamespace(
            outline_id=50,
            outline_layer=2,
            footprint=deck_area,
            pavement=deck_area,
            height=lambda xy: np.full(len(xy), 7.0),
        )
        axis = shapely.LineString([(0, 0), (120, 0)])
        fitted = fit_road_deck_connection(
            axis,
            {"class": "primary", "width": 3.5},
            deck,
            ground,
            zero,
            cut_length_m=20,
            cut_depth_m=1,
            occupied=shapely.Polygon(),
            ground_pavement=Mesh(native, terrain_triangles(faces)),
        )
        self.assertIsNotNone(fitted)
        samples = np.c_[np.zeros(51), np.linspace(-1.74, 1.74, 51)]
        np.testing.assert_allclose(
            fitted.road.height(samples), crown(samples), atol=2e-6
        )

    def test_road_deck_connection_fits_between_independent_clearance_controls(self):
        zero = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(height=zero)
        ground = BridgeGround(source, *lattice(np.arange(-10, 141, 5), [-25, 25], zero))
        receiving_area = shapely.box(105, -6, 135, 6)
        receiver = SimpleNamespace(
            footprint=receiving_area,
            pavement=receiving_area,
            outline_id=40,
            outline_layer=1,
            height=lambda xy: np.full(len(xy), 4.5),
        )
        axis = shapely.LineString([(0, 0), (120, 0)])

        def reservation(x0, x1, z, clearance):
            area = shapely.box(x0, -3, x1, 3)
            xyz = np.c_[np.asarray(area.exterior.coords)[:4], np.full(4, z)]
            return Mesh(xyz, np.array([[0, 1, 2], [0, 2, 3]])), area, clearance

        lower_in_cut = reservation(22, 24, -3.0, 2.7)
        options = {
            "cut_length_m": 30,
            "cut_depth_m": 0,
            "occupied": shapely.Polygon(),
            "lower": (lower_in_cut, reservation(65, 68, -1.5, 2.7)),
        }
        tags = {"class": "motorway", "width": 3.75}
        result = fit_road_deck_connection(
            axis,
            tags,
            receiver,
            ground,
            zero,
            upper=(reservation(35, 38, 8.0, 4.8), reservation(66, 69, 8.8, 4.8)),
            **options,
        )
        self.assertIsNotNone(result)
        (contact,) = result.contacts
        self.assertEqual(contact.outline_id, 40)
        self.assertTrue(contact.pavement.covers(shapely.Point(120, 0)))
        self.assertEqual(
            result.road.ground_pavement.intersection(lower_in_cut[1]).area, 0
        )
        np.testing.assert_allclose(
            result.road.height([[0, 0], [105, 0]]), [0, 4.5], atol=1e-6
        )
        for ceiling in (reservation(35, 38, 4.0, 4.8), reservation(66, 69, 5.5, 4.8)):
            self.assertIsNone(
                fit_road_deck_connection(
                    axis,
                    tags,
                    receiver,
                    ground,
                    zero,
                    upper=(ceiling,),
                    **options,
                )
            )

    def test_bridge_through_street_can_fit_apart_from_a_branching_deck_component(self):
        rows, scene = branching_bridge_scene()
        street = rows[3]["properties"]
        source = scene(rows)
        vertices, quads = lattice(
            np.arange(-150, 151, 3), np.arange(-45, 46, 3), source.height
        )
        cuts = shapely.box(-145, -43, 145, 43), shapely.box(-31, -18, 35, 24)
        for extent in cuts:
            (deck,) = plan_road_bridge_networks(
                source, vertices, quads, (), (), shapely.Polygon(), extent=extent
            )
            road = next(
                axis for _, axis, tags in source.features if tags.get("id") == 1
            )
            self.assertEqual(deck.carriageways, {id(road)})
            self.assertEqual({r.source for r in deck.ground_replacements}, {4, 5})
            centre = np.column_stack((np.linspace(-105, 105, 211), np.zeros(211)))
            self.assertTrue(np.isfinite(deck.height(centre[1:-1])).all())
            self.assertGreaterEqual(
                deck.height([[0, 0]])[0] - SLAB_DEPTH, LOWER_CLEARANCE["rail"]
            )
        fitted = assemble(source, 145)
        (deck,) = fitted.architecture.bridge_networks
        road_height = indexed_surface_elevations(fitted["road"])
        self.assertTrue(np.isfinite(road_height(centre)).all())
        rail_height = indexed_surface_elevations(fitted["rail head"])
        stations = np.linspace(-10, 10, 101)
        for side in (-1, 1):
            rail = np.c_[
                np.full(len(stations), side * RAIL_HEAD_SPACING_M / 2), stations
            ]
            heads = rail_height(rail)
            self.assertTrue(np.isfinite(heads).all())
            inside = abs(stations) < 3.5
            self.assertGreaterEqual(
                np.min(deck.soffit(rail[inside]) - heads[inside]),
                LOWER_CLEARANCE["rail"],
            )
        self.assertTrue(
            all(not deck.lower_routes.intersects(pier) for _, pier in deck.supports)
        )

        alternative = way(8, [(2100, 2000), (2320, 2050)], street)
        self.assertFalse(
            plan_road_bridge_networks(
                scene((*rows, alternative)),
                vertices,
                quads,
                (),
                (),
                shapely.Polygon(),
                extent=cuts[0],
            )
        )

    def test_trams_and_road_share_a_deck_above_an_independent_rail_line(self):
        rows, scene = branching_bridge_scene(span=140)
        source = scene(rows)
        offsets = street_trams_on_branching_bridge(source, half_span=70)
        fitted = assemble(source, 160)
        (deck,) = fitted.architecture.bridge_networks
        self.assertEqual(len(deck.tram_tracks), 2)
        self.assertGreater(deck.ground_anchors[0].length, 7.0)
        self.assertTrue(
            np.isfinite(indexed_surface_elevations(fitted["road"])([[0, 0]])).all()
        )
        heads = indexed_surface_elevations(fitted["rail head"])
        groove_z = indexed_surface_elevations(fitted["tram flangeway"])
        slot = (RailRecipe().gauge_m - FLANGEWAY_WIDTH_M) / 2
        stations = np.linspace(-140, 140, 1121)
        lower_stations = np.linspace(-10, 10, 81)
        for side in (-1, 1):
            for y in offsets:
                track = np.c_[
                    stations, np.full(len(stations), y + side * RAIL_HEAD_SPACING_M / 2)
                ]
                z = heads(track)
                self.assertTrue(np.isfinite(z).all())
                self.assertLessEqual(
                    np.max(abs(np.diff(z) / np.diff(stations))), TRAM_GRADE_LIMIT + 1e-5
                )
                inside = abs(stations) < 135
                np.testing.assert_allclose(
                    z[inside], deck.height(track[inside]) + RAIL_HEAD_RISE_M, atol=2e-6
                )
                groove = np.c_[stations, np.full(len(stations), y + side * slot)]
                depth = groove_z(groove)
                self.assertTrue(np.isfinite(depth).all())
                np.testing.assert_allclose(
                    depth[inside],
                    deck.height(groove[inside]) - FLANGEWAY_DEPTH_M,
                    atol=2e-6,
                )
            lower = np.c_[
                np.full(len(lower_stations), side * RAIL_HEAD_SPACING_M / 2),
                lower_stations,
            ]
            z = heads(lower)
            self.assertTrue(np.isfinite(z).all())
            below = abs(lower[:, 1]) < 3.5
            self.assertGreaterEqual(
                np.min(deck.soffit(lower[below]) - z[below]), LOWER_CLEARANCE["rail"]
            )

        source.tram_bridge_context = source.tram_bridge_context[:-1]
        self.assertFalse(assemble(source, 160).architecture.bridge_networks)

    def test_short_tram_bridge_selects_longer_ties_for_rail_clearance(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        source = scene(rows)
        offsets = street_trams_on_branching_bridge(source, half_span=16)
        fitted = assemble(source, 160)
        (deck,) = fitted.architecture.bridge_networks

        # A 16 m half-span and a 65 m nominal approach can climb only 4.86 m.
        self.assertLess(
            (16 + 65) * TRAM_GRADE_LIMIT, LOWER_CLEARANCE["rail"] + SLAB_DEPTH
        )
        self.assertEqual(len(deck.tram_tracks), 2)
        limits = np.sort([anchor.centroid.x for anchor in deck.ground_anchors])
        self.assertLess(limits[0], -120)
        self.assertGreater(limits[1], 120)
        x = np.linspace(limits[0] - 4, limits[1] + 4, 1001)
        heads = indexed_surface_elevations(fitted["rail head"])
        for y in offsets:
            for side in (-1, 1):
                z = heads(np.c_[x, np.full(len(x), y + side * RAIL_HEAD_SPACING_M / 2)])
                self.assertTrue(np.isfinite(z).all())
                self.assertLessEqual(
                    abs(np.diff(z) / np.diff(x)).max(), TRAM_GRADE_LIMIT + 1e-5
                )
        below = np.array([[RAIL_HEAD_SPACING_M / 2, 0], [-RAIL_HEAD_SPACING_M / 2, 0]])
        self.assertGreaterEqual(
            min(deck.soffit(below) - heads(below)), LOWER_CLEARANCE["rail"]
        )

    def test_walk_moves_under_tram_approach_to_reach_both_sidewalks(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        props = {"class": "path", "subclass": "footway", "surface": "paved"}
        column = 1531
        original = way(6, [(column, 1890), (column, 2000), (column, 2105)], props)
        banks = tuple(
            way(i, [(column - 20, y), (column + 185, y)], props)
            for i, y in ((8, 1890), (9, 2110))
        )

        def trial(sidewalks):
            source = scene((*rows, original, *sidewalks))
            street_trams_on_branching_bridge(source, half_span=16)
            return source

        source = trial(banks)
        world = assemble(source, 160)
        (deck,) = world.architecture.bridge_networks
        (walk,) = deck.relocated_walks
        self.assertEqual(walk.replacement.source, 6)
        self.assertIn(walk.replacement, deck.ground_replacements)
        self.assertLess(walk.added_distance_m, 60)
        self.assertGreater(walk.added_distance_m, 0)
        self.assertFalse(deck.ground_seams)
        foot = indexed_surface_elevations(world["sidewalk"])
        start, end = np.asarray(walk.course.coords)
        axis = np.linspace(start, end, 121)
        for offset in (-0.7, 0.0, 0.7):
            samples = axis + [offset, 0]
            np.testing.assert_allclose(foot(samples), 0, atol=2e-6)
            inside = shapely.contains_xy(deck.footprint, *samples.T)
            self.assertGreaterEqual(
                min(deck.soffit(samples[inside])), LOWER_CLEARANCE["path"]
            )
        for old, moved in zip(
            walk.replacement.axis.boundary.geoms, (start, end), strict=True
        ):
            np.testing.assert_allclose(
                foot(np.linspace(old.coords[0], moved, 81)), 0, atol=2e-6
            )
        removed = walk.replacement.axis.interpolate(0.5, normalized=True)
        old_edge = shapely.get_coordinates(removed)
        old_edge[:, 0] -= 0.85 * np.sign(walk.course.centroid.x - removed.x)
        self.assertFalse(np.isfinite(foot(old_edge)).any())
        self.assertFalse(assemble(trial(banks[:1]), 160).architecture.bridge_networks)

    def test_redundant_alley_mouth_yields_to_a_continuous_sidewalk(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        alley = way(
            6, [(1600, 2000), (1600, 1420)], {"class": "service", "service": "alley"}
        )
        walk = way(
            7, [(1450, 1930), (1760, 1930)], {"class": "path", "subclass": "footway"}
        )
        collector = way(9, [(1460, 1740), (1460, 1380)], {"class": "tertiary"})

        def build(connector, building=None):
            source = scene((*rows, alley, walk, connector, collector))
            street_trams_on_branching_bridge(source, half_span=16)
            if building is not None:
                source.features += (
                    ("building", building, {"building": "shed", "render_height": 5}),
                )
            return assemble(source, 160)

        grounds = [(1460, 1610), (1600, 1610)]
        world = build(way(8, grounds, {"class": "service"}))
        (deck,) = world.architecture.bridge_networks
        (removed,) = [row.axis for row in deck.ground_replacements if row.source == 6]
        self.assertLess(removed.length, 9)
        foot = indexed_surface_elevations(world["sidewalk"])
        road = indexed_surface_elevations(world["road"])
        pavement = np.c_[np.linspace(-68, -60, 17), np.full(17, 7.47)]
        np.testing.assert_allclose(foot(pavement), 0, atol=2e-6)
        self.assertFalse(np.isfinite(road(pavement)).any())
        retained = np.c_[np.full(50, -64), np.linspace(9, 41.4, 50)]
        detour = np.c_[np.linspace(-86, -64, 50), np.full(50, 41.6)]
        np.testing.assert_allclose(road(np.vstack((retained, detour))), 0, atol=2e-6)

        for fixture in (
            build(way(8, grounds, {"class": "service", "oneway": 1})),
            build(
                way(8, grounds, {"class": "service"}), shapely.box(-63.5, 4.5, -59, 6)
            ),
            build(way(8, grounds, {"class": "service"}), shapely.box(-77, 39, -72, 44)),
        ):
            self.assertFalse(
                any(
                    row.source == 6
                    for b in fixture.architecture.bridge_networks
                    for row in b.ground_replacements
                )
            )

    def test_steep_footway_can_use_stairs_under_a_tram_approach(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        props = {"class": "path", "subclass": "footway", "surface": "paved"}
        column = 1600
        banks = tuple(
            way(i, [(column - 35, y), (column + 35, y)], props)
            for i, y in ((8, 1870), (9, 2130))
        )

        def trial(tags):
            crossing = way(6, [(column, 1870), (column, 2000), (column, 2130)], tags)
            source = scene((*rows, crossing, *banks))
            street_trams_on_branching_bridge(source, half_span=16)

            def hillside(xy):
                x, y = xy.T
                return (
                    1.2
                    * np.clip((y + 3) / 6, 0, 1)
                    * np.clip((28 - abs(x + 64)) / 17, 0, 1)
                )

            source.height = hillside
            return assemble(source, 160)

        world = trial(props)
        (deck,) = world.architecture.bridge_networks
        (cut,) = deck.stepped_walks
        self.assertEqual(len(cut.stairs), 2)
        foot = indexed_surface_elevations(world["sidewalk"])
        for stair in cut.stairs:
            tread_centres = shapely.get_coordinates(shapely.centroid(stair.treads))
            np.testing.assert_allclose(foot(tread_centres), stair.heights, atol=2e-6)
            self.assertLessEqual(abs(np.diff(stair.heights)).max(), 0.20)
        for mesh, area, clearance in cut.clearance_floors:
            xy, roof_panels, floor_panels = surface_overlay(deck.top, mesh, area)
            self.assertGreater(len(xy), 0)
            soffit = face_height(deck.top, roof_panels, xy) - SLAB_DEPTH
            floor = face_height(mesh, floor_panels, xy)
            self.assertGreaterEqual(min(soffit - floor), clearance - 2e-6)
        floor_centres = shapely.get_coordinates(
            shapely.line_interpolate_point(
                cut.floor.route.line, np.linspace(0.1, 0.9, 9), normalized=True
            )
        )
        np.testing.assert_allclose(
            foot(floor_centres),
            cut.floor.surface.partition_heights(floor_centres),
            atol=2e-6,
        )
        step_free = trial(props | {"wheelchair": "yes"})
        self.assertFalse(
            any(deck.stepped_walks for deck in step_free.architecture.bridge_networks)
        )

    def test_tram_approach_shares_a_crosswalk_with_both_sidewalks_connected(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        old, shared = 1281, 1200
        crossings = tuple(
            way(identifier, [(x, y) for y in (1790, 1890, 2000, 2110, 2210)], tags)
            for identifier, x in ((6, old), (7, shared))
        )
        sidewalks = tuple(
            way(identifier, [(old, y), (shared, y)], tags)
            for identifier, y in ((8, 1890), (9, 2110))
        )

        def tram_site(walks):
            source = scene((*rows, *walks))
            street_trams_on_branching_bridge(source, half_span=16)
            return source

        source = tram_site((*crossings, *sidewalks))
        world = assemble(source, 160)
        (deck,) = world.architecture.bridge_networks
        (removed,) = (
            change for change in deck.ground_replacements if change.source == 6
        )
        paths = {attrs.get("id"): geom for _, geom, attrs in source.features}
        self.assertAlmostEqual(
            removed.axis.length, paths[8].distance(paths[9]), places=5
        )
        self.assertEqual(len(deck.ground_seams), 2)
        self.assertTrue(all(port.dwithin(paths[7], 2e-6) for port in deck.ground_seams))

        foot = indexed_surface_elevations(world["sidewalk"])
        stations = np.linspace(0, 1, 81)
        for path in (paths[8], paths[9]):
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(path, stations, normalized=True)
            )
            np.testing.assert_allclose(foot(xy), 0.0, atol=2e-6)
        self.assertTrue(
            np.isfinite(foot(shapely.get_coordinates(paths[6].boundary))).all()
        )
        self.assertFalse(np.isfinite(foot([[paths[6].centroid.x, -6]])).any())

        kept = shapely.get_coordinates(
            shapely.line_interpolate_point(paths[7], stations, normalized=True)
        )
        road = indexed_surface_elevations(world["road"])
        rail = indexed_surface_elevations(world["rail head"])
        groove = indexed_surface_elevations(world["tram flangeway"])
        elevation = np.maximum.reduce(
            (
                foot(kept),
                road(kept),
                rail(kept) - RAIL_HEAD_RISE_M,
                groove(kept) + FLANGEWAY_DEPTH_M,
            )
        )
        self.assertTrue(np.isfinite(elevation).all())
        self.assertLessEqual(
            np.max(abs(np.diff(elevation))) / (paths[7].length / 80), 0.08
        )

        disconnected = tram_site((*crossings, sidewalks[0]))
        self.assertFalse(assemble(disconnected, 160).architecture.bridge_networks)
        stairs = way(
            10,
            [(old, 2000), (1320, 2008)],
            tags | {"subclass": "steps", "layer": 1, "brunnel": "bridge"},
        )
        destination = tram_site((*crossings, *sidewalks, stairs))
        self.assertFalse(assemble(destination, 160).architecture.bridge_networks)

    def test_tram_approach_keeps_walks_on_both_levels(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        walks = tuple(
            way(
                identifier,
                [(x, 1790), (x, 2000), (x, 2210)],
                {"class": "path", "subclass": "footway"},
            )
            for identifier, x in ((6, 1750), (7, 1200))
        )
        source = scene((*rows, *walks))
        street_trams_on_branching_bridge(source, half_span=16)
        result = assemble(source, 160)
        (deck,) = result.architecture.bridge_networks
        paths = {tags.get("id"): axis for _, axis, tags in source.features}
        below, shared = paths[6], paths[7]
        self.assertTrue(deck.lower_routes.covers(below.intersection(deck.footprint)))
        self.assertFalse(deck.lower_routes.intersects(shared))
        self.assertEqual(len(deck.ground_seams), 2)
        self.assertTrue(all(edge.dwithin(shared, 1e-6) for edge in deck.ground_seams))
        self.assertFalse(any(pier.intersects(below) for _, pier in deck.supports))
        foot = indexed_surface_elevations(result["sidewalk"])
        for lane in (-0.7, 0.0, 0.7):
            y = np.linspace(-19, 19, 153)
            points = np.c_[np.full(len(y), below.centroid.x + lane), y]
            heights = foot(points)
            np.testing.assert_allclose(heights, 0, atol=2e-6)
            under = abs(y) < 4.12
            self.assertGreaterEqual(
                min(deck.soffit(points[under]) - heights[under]),
                LOWER_CLEARANCE["path"],
            )
        ground = terrain_grid(source, 160)
        (shifted,) = plan_road_bridge_networks(
            source,
            *ground,
            (),
            (),
            shapely.Polygon(),
            extent=shapely.box(-140, -24, 123, 19),
        )
        self.assertEqual(shifted.ground_seams, deck.ground_seams)
        self.assertTrue(shifted.lower_routes.equals(deck.lower_routes))

    def test_extended_tram_ramp_keeps_a_through_cross_street(self):
        rows, scene = branching_bridge_scene(span=32, ground_cells=1125)
        side = way(
            6,
            [(1350, 1750), (1350, 2000), (1350, 2250)],
            {"class": "minor", "width": 5},
        )
        source = scene((*rows, side))
        offsets = street_trams_on_branching_bridge(source, half_span=16)
        fitted = assemble(source, 160)
        (deck,) = fitted.architecture.bridge_networks
        self.assertEqual(len(deck.ground_seams), 2)
        self.assertEqual(len(deck.aprons), 2)
        cross_street = next(
            line for _, line, tags in source.features if tags.get("id") == 6
        )
        self.assertFalse(deck.lower_routes.intersects(cross_street))
        x = cross_street.centroid.x
        self.assertGreater(deck.height([[x, 0]])[0], 0.5)
        road = indexed_surface_elevations(fitted["road"])
        flangeway = indexed_surface_elevations(fitted["tram flangeway"])
        heads = indexed_surface_elevations(fitted["rail head"])
        stations = np.linspace(-25, 25, 401)
        for lane in (-1.25, 1.25):
            course = np.c_[np.full(len(stations), x + lane), stations]
            z = np.maximum.reduce(
                (
                    road(course),
                    flangeway(course) + FLANGEWAY_DEPTH_M,
                    heads(course) - RAIL_HEAD_RISE_M,
                )
            )
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(abs(np.diff(z) / np.diff(stations)).max(), 0.16 + 2e-6)
            np.testing.assert_allclose(z[[0, -1]], 0, atol=2e-6)
        for y in offsets:
            for offset in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
                track = np.c_[
                    np.linspace(x - 10, x + 10, 161), np.full(161, y + offset)
                ]
                np.testing.assert_allclose(
                    heads(track), deck.height(track) + RAIL_HEAD_RISE_M, atol=2e-6
                )
        below = np.array([[RAIL_HEAD_SPACING_M / 2, 0], [-RAIL_HEAD_SPACING_M / 2, 0]])
        self.assertGreaterEqual(
            min(deck.soffit(below) - heads(below)), LOWER_CLEARANCE["rail"]
        )

    def test_bridge_apron_keeps_a_native_sidewalk_at_grade(self):
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)))
        grid = lattice(np.arange(-20.0, 70, 2), np.arange(-20.0, 36, 2), source.height)
        ground = BridgeGround(source, *grid)
        footprint = shapely.box(0, -4, 48, 4)
        seam = shapely.LineString([(19, 4), (25, 4)])
        lead = shapely.LineString([(22, 4), (22, 29)])
        port = GroundRoadContact(
            shapely.LineString([(22, 0), (22, 4)]), lead, seam, 6, 0.16
        )
        top = patch_mesh(
            footprint, lambda xy: np.full(len(xy), 0.63), np.zeros(2), 2, breaks=(seam,)
        )
        walk = shapely.LineString([(10, 9), (34, 9)])
        sidewalk = walk.buffer(0.9, cap_style="flat")
        routes = (
            (lead, {"class": "minor", "width": 6}),
            (walk, {"class": "path", "subclass": "footway"}),
        )

        def fit(protected):
            return fit_side_road_aprons(
                top,
                footprint,
                (port,),
                ground,
                protected,
                0.045,
                None,
                routes,
                (),
                native_walks=sidewalk,
            )

        (apron,) = fit(shapely.Polygon())
        surface = indexed_surface_elevations(
            (apron.mesh.vertices, apron.mesh.triangles)
        )
        crossed = sidewalk.intersection(apron.footprint)
        self.assertGreater(crossed.area, 20)
        x, y = np.meshgrid(np.linspace(16, 28, 25), np.linspace(8.1, 9.9, 9))
        np.testing.assert_allclose(surface(np.c_[x.ravel(), y.ravel()]), 0, atol=2e-6)
        self.assertIsNone(fit(shapely.box(20, 8.2, 24, 9.2)))

        deck = RoadBridgeNetwork(
            footprint,
            sidewalk,
            sidewalk,
            1,
            frozenset(),
            None,
            top,
            close_surface(top, SLAB_DEPTH),
            (seam,),
            (port.inside,),
            aprons=(apron,),
        )
        source.features = [("transportation", axis, tags) for axis, tags in routes]
        with patch(
            "outshine.world.mesh.plan_road_bridge_networks", return_value=(deck,)
        ):
            world = assemble(source, 40)
        native = indexed_surface_elevations(world["sidewalk"])
        road = indexed_surface_elevations(world["road"])
        np.testing.assert_allclose(native(np.array([[17, 9], [27, 9]])), 0, atol=2e-6)
        np.testing.assert_allclose(
            road(np.array([[20, 9], [22, 9], [24, 9]])), 0, atol=2e-6
        )

    def test_bridge_and_approach_fit_a_steep_sidewalk_crossing_together(self):
        def hill(xy):
            x, y = xy.T
            return (
                0.18
                * np.clip(1 - abs(x - 22) / 2, 0, 1)
                * np.clip(1 - abs(y - 9) / 1.6, 0, 1)
            )

        source = SimpleNamespace(height=hill, optimize_bridge_surfaces=False)
        ground = BridgeGround(source, *terrain_grid(source, 40))
        footprint = shapely.box(0, -4, 48, 4)
        axis = shapely.LineString([(0, 0), (48, 0)])
        anchors = tuple(shapely.LineString([(x, -4), (x, 4)]) for x in (0, 48))
        seam = shapely.LineString([(19, 4), (25, 4)])
        lead = shapely.LineString([(22, 4), (22, 29)])
        inside = shapely.LineString([(22, 0), (22, 4)])
        contact = GroundRoadContact(inside, lead, seam, 6, 0.16)
        crossing = GroundCrossings(
            {inside: shapely.box(19, 0, 25, 4)}, (seam,), (contact,)
        )
        layout = BridgeLayout(footprint, (axis,), np.array([0.12]), anchors, (), ())
        rail = shapely.box(19, -3.9, 25, 3.92)
        rail_floor = Mesh(
            np.c_[np.asarray(rail.exterior.coords)[:4], np.full(4, -5.8)],
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        walk = shapely.LineString([(9, 9), (35, 9)])
        sidewalk = walk.buffer(0.9, cap_style="flat")
        routes = (
            (lead, {"class": "minor", "width": 6}),
            (walk, {"class": "path", "subclass": "footway"}),
        )
        top, solid, (apron,) = _fit_network(
            layout,
            (),
            (),
            ground,
            source,
            rail,
            contextual=False,
            ground_crossing=crossing,
            clearance_floors=((rail_floor, rail, LOWER_CLEARANCE["rail"]),),
            approach_routes=routes,
            side_road_reservations=SideRoadReservations(rail, sidewalk),
        )
        ground_faces = terrain_triangles(ground.quads)
        native_panels = shapely.polygons(ground.vertices[ground_faces, :2])
        affected = shapely.area(shapely.intersection(native_panels, sidewalk)) > 1e-8
        native_slopes = _face_gradients(
            ground.vertices[:, :2], ground_faces[affected], ground.vertices[:, 2]
        )
        self.assertGreater(np.linalg.norm(native_slopes, axis=1).max(), 0.08)
        points, faces = apron.mesh.vertices, apron.mesh.triangles
        crossed = (
            shapely.area(
                shapely.intersection(shapely.polygons(points[faces, :2]), sidewalk)
            )
            > 1e-8
        )
        slopes = _face_gradients(points[:, :2], faces[crossed], points[:, 2])
        self.assertLessEqual(np.linalg.norm(slopes, axis=1).max(), 0.0800001)
        xy, bank, fitted = surface_overlay(top, apron.mesh, seam, boundary=True)
        self.assertGreater(len(xy), 2)
        np.testing.assert_allclose(
            face_height(top, bank, xy), face_height(apron.mesh, fitted, xy), atol=2e-6
        )
        xy, above, below = surface_overlay(top, rail_floor, rail)
        self.assertGreaterEqual(
            min(
                face_height(top, above, xy)
                - face_height(rail_floor, below, xy)
                - SLAB_DEPTH
            ),
            LOWER_CLEARANCE["rail"] - 2e-6,
        )

        deck = RoadBridgeNetwork(
            footprint,
            rail,
            rail,
            1,
            frozenset(),
            None,
            top,
            solid,
            anchors,
            (axis,),
            aprons=(apron,),
            ground_seams=(seam,),
        )
        source.features = [("transportation", line, tags) for line, tags in routes]
        with patch(
            "outshine.world.mesh.plan_road_bridge_networks", return_value=(deck,)
        ):
            world = assemble(source, 40)
        walking = indexed_surface_elevations(world["sidewalk"])
        driving = indexed_surface_elevations(world["road"])
        x = np.linspace(12, 32, 501)
        path = np.c_[x, np.full_like(x, 9)]
        z = walking(path)
        off_sidewalk = ~np.isfinite(z)
        z[off_sidewalk] = driving(path[off_sidewalk])
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(abs(np.diff(z) / np.diff(x)).max(), 0.0800001)
        y = np.linspace(4.01, 18, 351)
        z = driving(np.c_[np.full_like(y, 22), y])
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(abs(np.diff(z) / np.diff(y)).max(), 0.16001)

    def test_shorter_cuts_first_and_failed_cuts_do_not_accumulate(self):
        network = "outshine.architecture.transport.road_bridge_networks"
        layout = SimpleNamespace(footprint=shapely.Polygon())
        long = GroundRouteReplacement(1, shapely.LineString([(0, 0), (0, 8)]))
        short = GroundRouteReplacement(2, shapely.LineString([(0, 0), (0, 5)]))
        with (
            patch(
                f"{network}.alley_closures", return_value=[("a", long), ("b", short)]
            ),
            patch(f"{network}._fit_network", side_effect=[None, None, "fit"]) as direct,
            patch(f"{network}._fit_walk_crossings", return_value=None),
            patch(f"{network}._fit_high_side_spans", return_value=None) as span,
        ):
            _, result = _fit_crossing_alternatives(
                layout,
                (),
                (),
                None,
                None,
                None,
                None,
                None,
                ground_crossing="both",
                ground_replacements=(),
                approach_routes=(),
            )
        self.assertEqual(
            [c.kwargs["ground_crossing"] for c in span.call_args_list], ["both", "b"]
        )
        self.assertEqual(
            [c.kwargs["ground_replacements"] for c in direct.call_args_list],
            [(), (short,), (long,)],
        )
        self.assertEqual(result[3], (long,))

    def test_expired_intact_fit_does_not_authorize_alley_closure(self):
        network = "outshine.architecture.transport.road_bridge_networks"
        with (
            patch(f"{network}.alley_closures") as closures,
            patch(f"{network}.monotonic", side_effect=[0, 6, 6, 6, 6, 6]),
            patch(f"{network}.BRIDGE_SURFACE_TIME_LIMIT_S", 5),
            patch(f"{network}._fit_network", return_value=None),
            patch(f"{network}._fit_walk_crossings", return_value=None),
            patch(f"{network}._fit_high_side_spans", return_value=None) as span,
        ):
            self.assertIsNone(
                _fit_crossing_alternatives(
                    None,
                    (),
                    (),
                    None,
                    None,
                    None,
                    None,
                    None,
                    ground_crossing="both",
                    ground_replacements=(),
                    approach_routes=(),
                )
            )
        span.assert_called_once()
        closures.assert_not_called()

    def test_raised_side_road_lands_beyond_a_lower_sidewalk(self):
        self._check_side_road(alternate_access=False)

    def test_keep_alley_mouth_even_when_a_detour_allows_closure(self):
        self._check_side_road(alternate_access=True)

    def _check_side_road(self, *, alternate_access):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)), optimize_bridge_surfaces=False
        )
        ground = BridgeGround(source, *terrain_grid(source, 80))
        deck = shapely.box(-48, -4, 48, 4)
        axis = shapely.LineString([(-48, 0), (48, 0)])
        anchors = tuple(shapely.LineString([(x, -4), (x, 4)]) for x in (-48, 48))
        layout = BridgeLayout(deck, (axis,), np.array([0.12]), anchors, (), ())
        inside = shapely.LineString([(0, 4), (0, 0)])
        lead = shapely.LineString([(0, 4), (0, 65)])
        seam = shapely.LineString([(-1.7, 4), (1.7, 4)])
        port = GroundRoadContact(inside, lead, seam, 3.4, 0.17)
        alley = shapely.LineString([(0, 0), (0, 65)])
        crossing = GroundCrossings(
            {alley if alternate_access else inside: shapely.box(-1.7, 0, 1.7, 4)},
            (seam,),
            (port,),
        )
        sidewalk = shapely.LineString([(-18, 7), (18, 7)])
        passage = shapely.LineString(
            [(0, -14), (0, 2.25 if alternate_access else 3.95)]
        )
        walking_tags = {"class": "path", "subclass": "footway"}
        access = (
            (
                (alley, {"class": "service", "service": "alley", "id": 42}),
                (shapely.LineString([(0, 40), (12, 40)]), {"class": "service"}),
                (shapely.LineString([(12, 32), (12, 48)]), {"class": "tertiary"}),
            )
            if alternate_access
            else ((alley, {"class": "service", "id": 42}),)
        )
        routes = (
            *access,
            (sidewalk, walking_tags),
            (passage, walking_tags),
        )
        opening = passage.buffer(0.9, cap_style="flat").intersection(
            shapely.box(-48, -3.95, 48, 3.95)
        )
        area = sidewalk.buffer(0.9, cap_style="flat")
        empty = shapely.Polygon()
        options = {
            "contextual": False,
            "ground_crossing": crossing,
            "tram_tracks": (),
            "limit_grade_change": False,
            "approach_routes": LowerRouteIndex(routes),
            "ground_replacements": (),
            "side_road_reservations": SideRoadReservations(empty, area),
        }
        lower = ((opening, LOWER_CLEARANCE["path"], opening),)
        self.assertIsNone(
            _fit_high_side_spans(
                layout,
                lower,
                (),
                ground,
                source,
                empty,
                **(
                    options
                    | {"side_road_reservations": SideRoadReservations(area, empty)}
                ),
            )
        )
        buildings = shapely.STRtree([])
        if alternate_access:
            (closure,) = alley_closures(crossing, deck, routes, empty, buildings)
            revised, removed = closure
            self.assertFalse(revised.road_ends)
            self.assertIsNotNone(
                _fit_network(
                    layout,
                    lower,
                    (),
                    ground,
                    source,
                    empty,
                    **(
                        options
                        | {
                            "ground_crossing": revised,
                            "ground_replacements": (removed,),
                        }
                    ),
                )
            )
        expanded, (result, revised, lower, replacements, _, _) = (
            _fit_crossing_alternatives(
                layout, lower, (), ground, source, empty, empty, buildings, **options
            )
        )
        top, solid, aprons = result
        self.assertGreater(revised.seams[0].centroid.y, area.bounds[3])
        self.assertEqual([row.source for row in replacements], [42])
        self.assertTrue(expanded.axes[0].is_simple)
        self.assertEqual(expanded.axes[0].coords[0], (0, 0))
        crossing_area = area.intersection(expanded.footprint)
        native = Mesh(ground.vertices, terrain_triangles(ground.quads))
        xy, above, below = surface_overlay(top, native, crossing_area)
        self.assertGreater(len(xy), 4)
        self.assertGreaterEqual(
            min(face_height(top, above, xy) - face_height(native, below, xy))
            - SLAB_DEPTH,
            LOWER_CLEARANCE["path"] - 2e-6,
        )
        lower_areas = shapely.union_all([band for band, _, _ in lower])
        structure = RoadBridgeNetwork(
            expanded.footprint,
            lower_areas,
            lower_areas,
            1,
            frozenset(),
            None,
            top,
            solid,
            anchors,
            expanded.axes,
            aprons=aprons,
            ground_pavement=revised.footprint,
            ground_replacements=replacements,
            ground_seams=revised.seams,
        )
        source.features = [("transportation", line, tags) for line, tags in routes]
        with patch(
            "outshine.world.mesh.plan_road_bridge_networks", return_value=(structure,)
        ):
            world = assemble(source, 80)
        soil = indexed_surface_elevations(world["ground"])
        np.testing.assert_allclose(
            soil(np.array([[1.2, 1], [1.2, 3], [1.2, 5]])), 0, atol=2e-6
        )
        walking = indexed_surface_elevations(world["sidewalk"])
        x = np.linspace(-12, 12, 241)
        np.testing.assert_allclose(walking(np.c_[x, np.full_like(x, 7)]), 0, atol=2e-6)
        driving = indexed_surface_elevations(world["road"])
        y = np.linspace(0, 55, 551)
        z = driving(np.c_[np.zeros_like(y), y])
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(abs(np.diff(z) / np.diff(y)).max(), 0.170001)

    def test_raised_side_road_joins_a_deck_through_a_local_terrain_patch(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)), optimize_bridge_surfaces=False
        )
        grid = lattice(np.arange(-12.0, 92, 2), np.arange(-15.0, 39, 2), source.height)
        ground = BridgeGround(source, *grid)
        deck = shapely.box(0, -4, 80, 4)
        axis = shapely.LineString([(0, 0), (80, 0)])
        anchors = tuple(shapely.LineString([(x, -4), (x, 4)]) for x in (0, 80))
        seam = shapely.LineString([(17.5, 4), (26.5, 4)])
        inside = shapely.LineString([(22, 0), (22, 4)])
        outside = shapely.LineString([(22, 4), (22, 31)])
        end = GroundRoadContact(inside, outside, seam, 9.0, 0.16)
        crossings = GroundCrossings(
            {inside: shapely.box(17.5, 0, 26.5, 4)}, (seam,), (end,)
        )
        grades = np.array([0.12])
        layout = BridgeLayout(deck, (axis,), grades, anchors, (), ())
        rail = shapely.box(18, -3.9, 26, 3.9)
        rail_floor = Mesh(
            np.c_[np.asarray(rail.exterior.coords)[:4], np.full(4, -5.1)],
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        clearance = ((rail_floor, rail, LOWER_CLEARANCE["rail"]),)
        self.assertIsNone(
            _network_top(
                deck,
                (axis,),
                grades,
                anchors,
                (),
                (),
                ground,
                source,
                ground_crossing=crossings,
                clearance_floors=clearance,
            )
        )

        def fit(protected, *, routes=(), replacements=(), contact=end):
            return _fit_network(
                layout,
                (),
                (),
                ground,
                source,
                protected,
                contextual=False,
                ground_crossing=replace(crossings, road_ends=(contact,)),
                clearance_floors=clearance,
                approach_routes=(
                    (contact.outside, {"class": "minor", "width": end.width}),
                    *routes,
                ),
                ground_replacements=replacements,
            )

        top, _, (apron,) = fit(rail)
        xy, span, landing = surface_overlay(top, apron.mesh, seam, boundary=True)
        self.assertGreater(len(xy), 2)
        deck_heights = face_height(top, span, xy)
        np.testing.assert_allclose(
            deck_heights, face_height(apron.mesh, landing, xy), atol=2e-6
        )
        xy, span, bed = surface_overlay(top, rail_floor, rail)
        self.assertGreater(len(xy), 0)
        headroom = (
            face_height(top, span, xy) - SLAB_DEPTH - face_height(rail_floor, bed, xy)
        )
        self.assertGreaterEqual(float(min(headroom)), LOWER_CLEARANCE["rail"] - 2e-6)
        self.assertFalse(apron.footprint.intersects(rail))
        self.assertGreaterEqual(apron.footprint.bounds[1], 4)
        neighbour = shapely.box(29.5, 6, 40, 27)
        _, _, (trimmed,) = fit(rail.union(neighbour))
        self.assertGreater(apron.footprint.intersection(neighbour).area, 0)
        self.assertEqual(trimmed.footprint.intersection(neighbour).area, 0)
        self.assertIsNone(fit(rail.union(shapely.box(19, 6, 25, 30))))
        receiving_lane = shapely.LineString([(10, 3.75), (39, 3.75)])
        routes = ((receiving_lane, {"class": "primary", "id": 81}),)
        self.assertIsNone(fit(rail, routes=routes))
        carried = (GroundRouteReplacement(81, receiving_lane),)
        self.assertIsNotNone(fit(rail, routes=routes, replacements=carried))
        first = shapely.LineString([(22, 4), (22, 6)])
        last = shapely.LineString([(22, 6), (22.6, 14), (22.6, 31)])
        bent = shapely.LineString([*first.coords, *last.coords[1:]])
        contact = replace(end, outside=first)
        road_tags = {"class": "minor", "width": end.width}
        self.assertIsNone(fit(rail, contact=contact))
        self.assertIsNone(
            fit(rail, contact=contact, routes=((last, road_tags | {"oneway": -1}),))
        )
        branch = shapely.LineString([(22, 6), (40, 22)])
        self.assertIsNone(
            fit(rail, contact=contact, routes=((last, road_tags), (branch, road_tags)))
        )
        bent_top, bent_solid, (bent_apron,) = fit(
            rail, contact=contact, routes=((last, road_tags),)
        )
        self.assertGreater(bent_apron.footprint.bounds[3], 13)
        points, faces = bent_apron.mesh.vertices, bent_apron.mesh.triangles
        pavement = bent.buffer(end.width / 2, cap_style="flat")
        paved = (
            shapely.area(
                shapely.intersection(shapely.polygons(points[faces, :2]), pavement)
            )
            > 1e-8
        )
        gradients = _face_gradients(points[:, :2], faces[paved], points[:, 2])
        legs = np.diff(np.asarray(bent.coords), axis=0)
        directions = legs / np.linalg.norm(legs, axis=1)[:, None]
        self.assertLessEqual(abs(gradients @ directions.T).max(), end.grade + 2e-7)
        network = RoadBridgeNetwork(
            deck,
            rail,
            rail,
            1,
            frozenset(),
            None,
            bent_top,
            bent_solid,
            anchors,
            (axis,),
            aprons=(bent_apron,),
            ground_seams=(seam,),
        )
        source.features = [
            ("transportation", line, road_tags) for line in (first, last)
        ]
        with patch(
            "outshine.world.mesh.plan_road_bridge_networks", return_value=(network,)
        ):
            world = assemble(source, 90)
        road = indexed_surface_elevations(world["road"])
        preview = indexed_surface_elevations(
            (bent_apron.mesh.vertices, bent_apron.mesh.triangles)
        )
        samples = np.array([[22.0, 4.1], [22.0, 7.0], [22.0, 10.0], [22.0, 25.0]])
        np.testing.assert_allclose(road(samples[:3]), preview(samples[:3]), atol=2e-6)
        self.assertAlmostEqual(road(samples[-1:])[0], 0.0, places=6)
        stations = np.linspace(0.01, 30.99, 125)
        drive = road(np.column_stack((np.full(len(stations), 22.0), stations)))
        self.assertTrue(np.isfinite(drive).all())
        self.assertLessEqual(
            np.max(abs(np.diff(drive) / np.diff(stations))), 0.16 + 2e-6
        )

    def test_lane_alignment_preserves_ports_and_explicit_width(self):
        span = shapely.LineString([(0, 0), (100, 0)])
        neighbor = shapely.LineString([(65, 5.0), (88, 2.8), (100, 3.4), (110, 4.0)])
        crossing = shapely.LineString([(30, -10), (30, 10)])
        tags = {"class": "secondary", "oneway": 1}
        lower = {"class": "primary", "oneway": 1}
        routes = ((neighbor, lower), (crossing, lower))
        alignment = separate_bridge_lane(span, tags, routes)
        self.assertIsNotNone(alignment)
        self.assertEqual(alignment.lower_width, 3.25)
        self.assertEqual(alignment.axis.boundary, span.boundary)
        self.assertTrue(alignment.axis.crosses(crossing))
        self.assertFalse(
            alignment.axis.buffer(3.25 / 2, cap_style="flat")
            .intersection(neighbor.buffer(3.25 / 2, cap_style="flat"))
            .area
        )
        self.assertIsNone(separate_bridge_lane(span, tags | {"width": 3.25}, routes))
        self.assertIsNone(
            separate_bridge_lane(span, tags, ((neighbor, lower | {"lanes": 2}),))
        )
        reverse = separate_bridge_lane(span.reverse(), tags | {"oneway": -1}, routes)
        self.assertIsNotNone(reverse)
        self.assertTrue(reverse.axis.reverse().equals_exact(alignment.axis, 2e-6))

    def test_ground_contact_excludes_tangencies_at_the_pavement_edge(self):
        apron = shapely.box(0, 0, 10, 4)
        inside = shapely.LineString([(1, 1), (5, 1)])
        tangent = shapely.LineString([(6, 5), (9, 5)])
        routes = (
            (inside, {"class": "minor", "width": 2}),
            (tangent, {"class": "minor", "width": 2}),
        )
        contact = _approach_contacts(apron, routes, ())
        self.assertEqual(contact.geom_type, "Polygon")
        self.assertAlmostEqual(contact.area, 8.0)
        self.assertTrue(contact.covers(inside))
        self.assertFalse(contact.covers(shapely.Point(8, 4)))

    def test_clearance_index_keeps_pavement_hits_in_source_order(self):
        footprint = shapely.box(0, 0, 10, 10)
        wide = shapely.LineString([(2, 12), (8, 12)])
        separate = shapely.MultiLineString([[(-20, 2), (-20, 8)], [(30, 2), (30, 8)]])
        track = shapely.MultiLineString([[(4, -2), (4, 12)], [(6, -2), (6, 12)]])
        roads = (
            (wide, {"class": "secondary", "width": 5, "id": 1}),
            (separate, {"class": "secondary", "id": 2}),
            (track, {"class": "rail", "id": 3}),
        )
        index = LowerRouteIndex(roads)
        self.assertEqual([tags["id"] for _, tags in index.query(footprint)], [1, 3])
        exact = tuple(_lower_routes(footprint, (), (), roads))
        self.assertEqual(len(exact), 2)
        self.assertEqual(tuple(_lower_routes(footprint, (), (), index)), exact)

    def test_standalone_bridge_checks_ground_beyond_the_view_crop(self):
        bridge = shapely.LineString([(-100, 0), (100, 0)])
        lower = shapely.LineString([(0, -20), (0, 20)])
        tags = {"class": "secondary"}
        contacts = {
            (1, (x, 0.0)): BridgeApproach(
                np.array([[x, 0.0], [1.6 * x, 0.0]]), True, True
            )
            for x in (-100.0, 100.0)
        }

        def grid(radius, *, ridge=False):
            edge = int(np.ceil(radius / 2)) * 2
            axis = np.arange(-edge, edge + 1, 2.0)
            return lattice(
                axis,
                axis,
                lambda xy: np.maximum(0.0, 12.0 - abs(xy[:, 0] - 80)) * ridge,
            )

        source = SimpleNamespace(
            features=(
                ("transportation", bridge, tags | {"brunnel": "bridge", "layer": 1}),
            ),
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=(contacts, ((lower, tags),)),
            road_terrain=SimpleNamespace(
                grid_for_bounds=lambda bounds: grid(max(abs(bounds)))
            ),
        )
        (uncropped,) = plan_road_bridges(source, *grid(125), shapely.Polygon(), set())
        (cropped,) = plan_road_bridges(source, *grid(30), shapely.Polygon(), set())
        np.testing.assert_array_equal(cropped.top.vertices, uncropped.top.vertices)
        source.optimize_bridge_surfaces = False
        with patch(
            "outshine.architecture.transport.road_bridges.linprog", wraps=linprog
        ) as fit:
            (baseline,) = plan_road_bridges(source, *grid(30), shapely.Polygon(), set())
        self.assertEqual(len(fit.call_args_list), 1)
        np.testing.assert_array_equal(
            fit.call_args.args[0], np.zeros(len(baseline.station))
        )
        self.assertGreaterEqual(baseline.height([[0, 0]])[0] - SLAB_DEPTH, 4.8)
        np.testing.assert_allclose(
            baseline.height(baseline.sections[[0, -1]].mean(axis=1)), 0, atol=1e-7
        )
        source.road_terrain.grid_for_bounds = lambda bounds: grid(
            max(abs(bounds)), ridge=True
        )
        self.assertFalse(
            plan_road_bridges(source, *grid(125, ridge=True), shapely.Polygon(), set())
        )
        self.assertFalse(plan_road_bridges(source, *grid(30), shapely.Polygon(), set()))

    def test_profile_floor_envelope_retains_the_worst_clearance_witness(self):
        samples = np.linspace(0, 1, 65)
        panels = np.repeat(np.arange(4), len(samples))
        fractions = np.tile(samples, 4)
        rows = np.arange(len(panels))
        clearance = np.interp(fractions, [0, 0.5, 1], [2, 4, 1]) + panels
        floor = csr_matrix(
            (
                np.r_[1 - fractions, fractions],
                (np.tile(rows, 2), np.r_[panels, panels + 1]),
            ),
            shape=(len(rows), 5),
        )
        packed, limits = pack_profile_floor(floor, clearance)
        self.assertLessEqual(len(limits), 4 * 6)
        elevations = np.random.default_rng(42).uniform(0, 9, size=(5, 300))
        np.testing.assert_allclose(
            np.max(clearance[:, None] - floor @ elevations, axis=0),
            np.max(limits[:, None] - packed @ elevations, axis=0),
            atol=1e-10,
        )

    def test_ground_road_clearance_is_constrained_only_on_the_overlap(self):
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)))
        ground = BridgeGround(source, *terrain_grid(source, 85))
        stations = np.array([0.0, 80.0])
        sections = np.array([[[0.0, -2.0], [0.0, 2.0]], [[80.0, -2.0], [80.0, 2.0]]])
        guide = SimpleNamespace(station=stations, sections=sections, stair_contacts=())
        pavement = sample_profile(guide, ground.sections)
        crossing = shapely.box(60, -1, 64, 1)
        tangent = shapely.box(0, 2, 8, 5)
        floors, limits = ground.deck_floor(
            pavement, stations, ((crossing, 4.8, crossing), (tangent, 4.8, tangent))
        )
        np.testing.assert_array_less((limits - floors @ [0, 8]).max(), 1e-6)
        self.assertAlmostEqual((limits - floors @ [0, 7]).max(), 5.95 - 5.25)

    def test_standalone_bridge_clears_a_road_near_the_ascending_approach(self):
        tags = {"class": "secondary"}
        span = shapely.LineString([(-96, 0), (96, 0)])
        crossing = shapely.LineString([(-55.125, -12), (-55.125, 12)])
        below = tags | {"width": 3.5}
        ports = {
            (1, (x, 0.0)): BridgeApproach(np.array([[x, 0], [1.5 * x, 0]]), True, True)
            for x in (-96.0, 96.0)
        }
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", span, tags | {"brunnel": "bridge", "layer": 1}),
                ("transportation", crossing, below),
            ],
            road_bridge_context=(ports, ((crossing, below),)),
            optimize_bridge_surfaces=False,
        )
        world = assemble(source, 125)
        (bridge,) = world.architecture.road_bridges
        verts, faces = world.ground_pavement("road")
        footprint = bridge.footprint.intersection(route_area(crossing, 3.5))
        ground = Mesh(verts, faces)
        xy, upper, lower = surface_overlay(bridge.top, ground, footprint)
        self.assertGreater(len(xy), 0)
        height = face_height(bridge.top, upper, xy) - face_height(ground, lower, xy)
        self.assertGreaterEqual(height.min() - SLAB_DEPTH, 4.8)

    def test_bridge_can_extend_its_seat_along_the_mapped_ground_course(self):
        road = {"class": "motorway", "width": 7.5, "oneway": 1}
        span = shapely.LineString([(0, 0), (150, 0)])
        approach = shapely.LineString([(0, 0), (-20, 0), (-70, -4), (-110, -4)])
        departure = shapely.LineString([(150, 0), (180, 0)])
        retained = shapely.LineString([(6, -20), (6, 20)])
        routes = (
            (approach, road | {"id": 1}),
            (departure, road | {"id": 2}),
            (retained, {"class": "secondary", "width": 7.5, "id": 3}),
        )
        contacts = {
            (1, axis.coords[0]): BridgeApproach(
                np.asarray(axis.coords),
                True,
                True,
                sources=(GroundRouteReplacement(way, axis),),
            )
            for way, axis in enumerate((approach, departure), 1)
        }
        source = SimpleNamespace(
            features=[
                (
                    "transportation",
                    span,
                    road | {"brunnel": "bridge", "layer": 1, "id": 4},
                ),
                *(("transportation", axis, tags) for axis, tags in routes),
            ],
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=(contacts, routes),
            optimize_bridge_surfaces=False,
        )
        world = assemble(source, 200)
        (bridge,) = world.architecture.road_bridges
        west = bridge.sections[0].mean(axis=0)
        self.assertLess(west[0], -70)
        self.assertLess(shapely.Point(west).distance(approach), 2e-6)
        self.assertAlmostEqual(bridge.height(west[None, :])[0], 0.0)
        fitted = bridge.height(bridge.sections.mean(axis=1))
        grade = np.abs(np.diff(fitted) / np.diff(bridge.station)).max()
        self.assertLessEqual(grade, GRADE_LIMITS["motorway"] + 1e-6)
        footprint = bridge.footprint.intersection(route_area(retained, 7.5))
        ground = Mesh(*world.ground_pavement("road"))
        pavement = indexed_surface_elevations((ground.vertices, ground.triangles))
        np.testing.assert_allclose(pavement([[-108, -4], [178, 0]]), 0, atol=1e-6)
        xy, high, low = surface_overlay(bridge.top, ground, footprint)
        self.assertGreater(len(xy), 0)
        height = face_height(bridge.top, high, xy) - face_height(ground, low, xy)
        self.assertGreaterEqual(height.min() - SLAB_DEPTH, 4.8)

    def test_remaining_bridge_keeps_clearance_off_its_ground_approach(self):
        bridge = shapely.LineString([(-80, 0), (80, 0)])
        entry = shapely.LineString([(-80, 0), (-150, 0)])
        exit_road = shapely.LineString([(80, 0), (150, 0)])
        lower = shapely.LineString([(0, -12), (0, 12)])
        side = shapely.LineString([(-143, -12), (-143, 0), (-150, 0)])
        tags = {"class": "secondary", "width": 7.0}
        contacts = {
            (1, end): BridgeApproach(np.asarray(axis.coords), True, True)
            for end, axis in zip(
                ((-80.0, 0.0), (80.0, 0.0)), (entry, exit_road), strict=True
            )
        }
        ground = tuple((axis, tags) for axis in (entry, exit_road, lower, side))
        source = SimpleNamespace(
            features=(
                ("transportation", bridge, tags | {"brunnel": "bridge", "layer": 1}),
                *(("transportation", axis, props) for axis, props in ground),
            ),
            height=lambda xy: np.zeros(len(xy)),
            optimize_bridge_surfaces=False,
            road_bridge_context=(contacts, ground),
        )
        grid = np.arange(-152, 153, 4.0)
        vertices, quads = lattice(grid, np.arange(-20, 21, 4.0), source.height)
        extent = shapely.box(-150, -20, 150, 20)
        (deck,) = fit_remaining_road_crossings(
            source, vertices, quads, extent, shapely.Polygon(), frozenset()
        )
        bridge_tags = source.features[0][2]
        del bridge_tags["layer"]
        (inferred,) = fit_remaining_road_crossings(
            source, vertices, quads, extent, shapely.Polygon(), frozenset()
        )
        self.assertNotIn("layer", bridge_tags)
        self.assertEqual(inferred.outline_layer, deck.outline_layer)
        self.assertTrue(inferred.footprint.equals(deck.footprint))
        self.assertEqual(deck.carriageways, frozenset({id(bridge)}))
        self.assertTrue(deck.ground_pavement.covers(shapely.Point(-143, 0)))
        self.assertFalse(deck.lower_routes.intersects(side))
        self.assertTrue(deck.lower_routes.intersects(lower))
        self.assertGreaterEqual(deck.height([[0, 0]])[0] - SLAB_DEPTH, 4.8)
        ties = shapely.get_coordinates(shapely.centroid(deck.ground_anchors))
        np.testing.assert_allclose(deck.height(ties), 0, atol=2e-6)
        with patch(
            "outshine.architecture.transport.road_bridge_networks._network_top",
            return_value=None,
        ) as fit:
            fallback = fit_remaining_road_crossings(
                source, vertices, quads, extent, shapely.Polygon(), frozenset()
            )
        self.assertFalse(fallback)
        fit.assert_called_once()

    def test_seated_bridge_end_opens_the_guard_and_joins_the_ground(self):
        footprint = shapely.box(-15, -1.5, 15, 1.5)
        seat_area = shapely.box(12, -1.5, 15, 1.5)
        native = lambda xy: np.zeros(len(xy))

        def deck_height(xy):
            return 0.03 + 0.1 * np.maximum(12 - xy[:, 0], 0)

        source = SimpleNamespace(features=(), height=native)
        vertices, quads = terrain_grid(source, 25)
        ground = Mesh(vertices, terrain_triangles(quads))
        hinge = shapely.LineString([(12, -1.5), (12, 1.5)])
        top = patch_mesh(footprint, deck_height, np.zeros(2), 1.25, breaks=(hinge,))
        self.assertIsNone(
            fit_bridge_seat(top, ground, seat_area, seat_area.buffer(0.1))
        )
        seat = fit_bridge_seat(top, ground, seat_area, seat_area.buffer(0.75))
        self.assertIsNotNone(seat)
        empty = shapely.Polygon()
        deck = RoadBridgeNetwork(
            footprint,
            empty,
            empty,
            1,
            frozenset(),
            None,
            top,
            close_surface(top, SLAB_DEPTH),
            (),
            (),
            piers=(),
            ground_seats=(seat,),
        )
        with patch(
            "outshine.world.mesh.plan_road_bridge_networks", return_value=(deck,)
        ):
            world = assemble(source, 25)
        [installed] = world.architecture.bridge_networks[0].ground_seats
        self.assertTrue(installed.footprint.equals(seat_area))
        self.assertAlmostEqual(support_height(world["road"], (13.15, 0.35)).max(), 0.03)
        self.assertFalse(len(support_height(world["ground"], (13.15, 0.35))))
        self.assertAlmostEqual(
            support_height(world["ground"], (13.15, -1.5)).max(), 0.03
        )
        self.assertFalse(len(support_height(world["bridge deck"], (13.15, -1.55))))
        self.assertGreater(
            support_height(world["bridge deck"], (11.25, -1.55)).max(), 0.9
        )

    def test_short_mapped_span_uses_full_ground_approaches_for_clearance(self):
        axis = shapely.LineString([(-12, 0), (12, 0)])
        entry = shapely.LineString([(-12, 0), (-108, 0)])
        exit_road = shapely.LineString([(12, 0), (108, 0)])
        below = shapely.LineString([(0, -40), (0, 40)])
        trunk = {"class": "trunk", "oneway": 1}
        local = {"class": "secondary"}
        approaches = {
            (1, (-12, 0)): BridgeApproach(np.asarray(entry.coords), True, False),
            (1, (12, 0)): BridgeApproach(np.asarray(exit_road.coords), False, True),
        }
        roads = ((entry, trunk), (exit_road, trunk), (below, local))
        source = SimpleNamespace(
            features=[
                ("transportation", axis, trunk | {"brunnel": "bridge", "layer": 1}),
                *(("transportation", line, tags) for line, tags in roads),
            ],
            height=lambda xy: np.zeros(len(xy)),
            lat=0,
            lon=0,
            datum=0,
            metres=np.full(2, 111000.0),
            road_bridge_context=(approaches, roads),
        )
        world = assemble(source, 120)
        self.assertFalse(world.architecture.road_crossing_gaps)
        (bridge,) = world.architecture.bridge_networks
        self.assertEqual(bridge.carriageways, frozenset({id(axis)}))
        self.assertGreaterEqual(bridge.height([[0, 0]])[0] - SLAB_DEPTH, 4.8)
        np.testing.assert_allclose(
            support_height(world["road"], (0, 0)).min(), 0, atol=1e-7
        )
        np.testing.assert_allclose(
            np.unique(support_height(world["road"], (-25, 0)).round(8)),
            bridge.height([[-25, 0]]),
            atol=1e-7,
        )
        self.assertEqual(support_height(world["road"], (-105, 0)).max(), 0)
        self.assertEqual(
            {r.source for r in bridge.ground_replacements},
            {shapely.normalize(entry), shapely.normalize(exit_road)},
        )
        path = bridge.axes[0]
        xy = shapely.get_coordinates(shapely.segmentize(path, 0.2))
        z = bridge.height(xy)
        np.testing.assert_allclose(z[[0, -1]], 0, atol=1e-7)
        self.assertLessEqual(
            np.max(abs(np.diff(z)) / np.linalg.norm(np.diff(xy, axis=0), axis=1)),
            0.08501,
        )
        shift = np.array([1.35, -0.8])
        moved = SimpleNamespace(**vars(source))
        moved.features = [
            (name, translate(line, *shift), tags)
            for name, line, tags in source.features
        ]
        moved.road_bridge_context = (
            {
                (level, tuple(point + shift)): replace(
                    approach, points=approach.points + shift
                )
                for (level, point), approach in approaches.items()
            },
            tuple((translate(line, *shift), tags) for line, tags in roads),
        )
        (translated,) = assemble(moved, 120).architecture.bridge_networks
        np.testing.assert_allclose(
            translated.height(xy[1:-1] + shift), z[1:-1], atol=1e-5
        )

        extent = shapely.box(-120, -120, 120, 120)
        pier, lower, upper = next(
            (pier, bottom, top)
            for pier, bottom, top in network_dry_supports(
                bridge,
                source.height,
                source.height,
                extent,
                shapely.Polygon(),
            )
            if top > 3
        )
        x, y = pier.centroid.coords[0]
        house = shapely.box(x - 3, y - 3, x + 3, y + 3)
        decks, supports, attachments = bridge_clearances(
            source,
            roads,
            (bridge,),
            (),
            extent,
            source.height,
            source.height,
            shapely.Polygon(),
        )
        clearances = BuildingClearances(
            source,
            roads,
            (),
            lambda _: (0, 0),
            decks,
            supports,
            attachments,
            road_decks=(bridge,),
        )
        form = SimpleNamespace(
            polygon=house,
            foundation=None,
            bottom=-0.3,
            top=2.6,
            passages=(),
            station=None,
        )
        adjustment = clearances.adjustment(form, {"id": 77})
        (part,) = adjustment.adjusted
        self.assertTrue(adjustment.reason.startswith("bridge support"))
        self.assertAlmostEqual(house.area - part.geometry.area, pier.area, places=5)
        self.assertFalse(part.geometry.covers(shapely.Point(x, y)))
        self.assertTrue(part.geometry.covers(shapely.Point(x, y + 2)))
        heights = support_height(world["bridge deck"], (x, y))
        self.assertTrue(np.isclose(heights, upper).any())
        self.assertTrue(np.isclose(heights, lower).any())

    def test_approach_transfer_uses_source_evidence_where_road_axes_coincide(self):
        source = shapely.LineString([(-14, 0), (14, 0)])
        independent = shapely.LineString([(0, 0), (10, 0)])
        transverse = shapely.LineString([(2, -10), (2, 10)])
        extension = shapely.LineString([(-8, 0), (8, 0)])
        roads = [
            (axis, {"class": "service", "id": identifier})
            for identifier, axis in enumerate((source, independent, transverse), 71)
        ]
        for records in (roads, roads[::-1]):
            transfers = GroundRoadTransfers(records)
            (inferred,) = transfers.replacements((extension,))
            self.assertEqual(inferred.source, 71)
            np.testing.assert_allclose(inferred.axis.bounds, [-8, 0, 0, 0], atol=1e-5)
            (identified,) = transfers.replacements(
                (extension,), (GroundRouteReplacement(71, source),)
            )
            self.assertEqual(identified.source, 71)
            self.assertTrue(identified.axis.equals(extension))

    def test_tie_overlap_keeps_the_independent_road_clearance(self):
        extension = shapely.LineString([(0, 0), (20, 0)])
        approach = shapely.LineString([(0, 0), (50, 0)])
        below = shapely.LineString([(17, -12), (17, 12)])
        footprint = shapely.box(0, -3, 20.5, 3)
        roads = (
            (approach, {"class": "service", "id": 81}),
            (below, {"class": "service", "id": 82}),
        )
        (reservation,) = _lower_routes(
            footprint,
            (shapely.Point(0, 0),),
            (extension,),
            roads,
            carried_routes=(GroundRouteReplacement(81, extension),),
        )
        self.assertTrue(reservation[0].covers(shapely.Point(17, 0)))
        self.assertFalse(reservation[0].covers(shapely.Point(20.25, 0)))

    def test_motorway_crossing_keeps_clearance_through_a_ground_fork(self):
        bridge = shapely.LineString([(0, 0), (120, 0)])
        entry = shapely.LineString([(0, 0), (-100, 0)])
        exit_road = shapely.LineString([(120, 0), (151, 0)])
        arms = tuple(
            GroundRoadArm(shapely.LineString([(151, 0), (217, y)]), width, 0.07)
            for y, width in ((0, 7.5), (22, 3.75))
        )
        lower = shapely.LineString([(97, -28), (97, 28)])
        tags = {"class": "motorway", "oneway": 1, "surface": "paved"}
        features = (
            ("transportation", bridge, tags | {"brunnel": "bridge", "layer": 1}),
            ("transportation", entry, tags),
            ("transportation", exit_road, tags),
            ("transportation", lower, {"class": "secondary"}),
            *(("transportation", arm.axis, tags) for arm in arms),
        )
        contacts = {
            (1, (0.0, 0.0)): BridgeApproach(
                np.asarray(entry.coords),
                True,
                False,
                road=GroundRoadArm(entry, 7.5, 0.07),
            ),
            (1, (120.0, 0.0)): BridgeApproach(
                np.asarray(exit_road.coords),
                False,
                True,
                arms,
                road=GroundRoadArm(exit_road, 7.5, 0.07),
            ),
        }
        source = SimpleNamespace(
            features=features,
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=(
                contacts,
                tuple((axis, row) for _, axis, row in features[1:]),
            ),
        )
        extent = shapely.box(-245, -245, 245, 245)
        grid = terrain_grid(source, 245)
        occupied = shapely.Polygon()
        [deck] = plan_road_bridge_networks(
            source, *grid, (), (), occupied, extent=extent
        )
        self.assertEqual(deck.carriageways, frozenset({id(bridge)}))
        self.assertEqual(len(deck.ground_anchors), 3)
        self.assertGreaterEqual(deck.height([[97, 0]])[0] - SLAB_DEPTH, 4.8)
        self.assertFalse(deck.earthworks.covers(shapely.Point(97, 0)))
        self.assertTrue(deck.earthworks.covers(shapely.Point(151, 0)))
        for axis in deck.axes:
            positions = shapely.get_coordinates(shapely.segmentize(axis, 0.25))[1:-1]
            heights = deck.height(positions)
            self.assertTrue(np.isfinite(heights).all())
            delta = np.linalg.norm(np.diff(positions, axis=0), axis=1)
            self.assertLessEqual(np.max(abs(np.diff(heights)) / delta), 0.07001)
        cropped = shapely.box(-190, -190, 190, 190)
        horizons = []

        def regional_ground(bounds):
            horizons.append(bounds)
            return terrain_grid(source, max(abs(bounds)))

        source.road_terrain = SimpleNamespace(grid_for_bounds=regional_ground)
        [regional] = plan_road_bridge_networks(
            source, *terrain_grid(source, 190), (), (), occupied, extent=cropped
        )
        self.assertGreater(horizons[0][2], 215.0)
        self.assertTrue(deck.footprint.equals_exact(regional.footprint, 1e-7))
        contacts[1, (120.0, 0.0)] = replace(contacts[1, (120.0, 0.0)], junction=())
        self.assertFalse(
            plan_road_bridge_networks(source, *grid, (), (), occupied, extent=extent)
        )

    def test_an_outlined_deck_reports_only_unfitted_end_fragments(self):
        axis = shapely.LineString([(-30, 0), (30, 0)])
        outline = shapely.box(-20, -3, 20, 3)
        extent = shapely.box(-40, -10, 40, 10)
        deck = SimpleNamespace(
            footprint=outline,
            pavement=outline,
            outline_layer=1,
            height=lambda xy: np.full(len(xy), 6.0),
        )
        ground = lambda xy: np.where(xy[:, 0] < 0, 1.0, 6.0)
        [gap] = unjoined_road_deck_ends(axis, axis, deck, extent, ground)
        self.assertEqual(gap.layer, 1)
        self.assertTrue(gap.fragment.equals(shapely.LineString([(-30, 0), (-20, 0)])))
        self.assertAlmostEqual(gap.height_step_m, 5.0)

        settled = axis.difference(shapely.box(-26, -3, -19, 3))
        self.assertFalse(
            tuple(unjoined_road_deck_ends(axis, settled, deck, extent, ground))
        )

    def test_unjoined_oblique_deck_keeps_only_its_supported_pavement(self):
        axis = shapely.LineString([(-30.3, -12.4), (27.1, 9.7)])
        outline = shapely.box(-20.0, -15.0, 20.0, 11.0)
        crossing = shapely.LineString([(0, -22), (0, 22)])
        features = [
            (
                "transportation",
                axis,
                {"class": "service", "brunnel": "bridge", "layer": 1},
            ),
            (
                "transportation",
                outline,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            ("transportation", crossing, {"class": "service"}),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        decks = local_viaducts(features, shapely.box(-40, -40, 40, 40), source.height)
        [deck] = decks
        world = assemble(source, 40, decks)
        self.assertEqual(len(world.architecture.road_deck_end_gaps), 2)
        self.assertFalse(world.architecture.road_crossing_gaps)
        z = indexed_surface_elevations(world["road"])
        self.assertFalse(np.isfinite(z([axis.coords[0], axis.coords[-1]])).any())
        self.assertAlmostEqual(
            z([axis.interpolate(0.5, normalized=True).coords[0]])[0], deck.elevation
        )

    def test_replacing_one_deck_preserves_the_other_level_of_the_same_outline(self):
        footprint = shapely.box(-20, -4, 20, 4)
        axis = shapely.LineString([(-20, 0), (20, 0)])
        empty = shapely.Polygon()
        lower = Viaduct(
            footprint,
            footprint,
            1,
            frozenset(),
            empty,
            np.zeros(2),
            np.array([1.0, 0.0]),
            40.0,
            6.0,
            0.0,
            supports=(),
            outline_id=17,
        )
        upper = replace(lower, outline_layer=2, elevation=12.0)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                *(
                    ("transportation", footprint, {"class": "bridge", "layer": level})
                    for level in (1, 2)
                ),
                (
                    "transportation",
                    shapely.LineString([(-20, 18), (20, 18)]),
                    {"class": "minor"},
                ),
            ],
        )
        top = patch_mesh(footprint, lower.height, np.zeros(2), 2.0)
        replacement = RoadBridgeNetwork(
            footprint,
            empty,
            empty,
            1,
            frozenset(),
            footprint,
            top,
            close_surface(top, SLAB_DEPTH),
            (),
            (axis,),
        )
        with patch(
            "outshine.world.mesh.plan_road_bridge_networks", return_value=(replacement,)
        ):
            world = assemble(source, 40, (lower, upper))
        self.assertEqual(len(world.architecture.viaducts), 1)
        self.assertIs(world.architecture.viaducts[0], upper)
        pavement = indexed_surface_elevations(world["road"])
        self.assertAlmostEqual(pavement([[0.0, 0.0]], ceiling=8.0)[0], 6.0)
        self.assertAlmostEqual(pavement([[0.0, 0.0]])[0], 12.0)
        (raised,) = world.raised_pavement()
        raised_height = indexed_surface_elevations(raised)
        self.assertAlmostEqual(raised_height([[0.0, 0.0]])[0], 12.0)
        self.assertTrue(np.isfinite(pavement([[0.0, 18.0]])[0]))
        self.assertEqual(raised_height([[0.0, 18.0]])[0], -np.inf)

    def test_restricted_service_crossing_fits_the_lower_cut_and_fixed_road_ties(self):
        upper = shapely.LineString([(-25, 0), (72, 0)])
        lower = shapely.LineString([(0, -70), (0, 70)])
        deck = shapely.box(-25, -1.7, 72, 1.7)
        ends = tuple(shapely.LineString([(x, -1.7), (x, 1.7)]) for x in (-25, 72))
        layout = BridgeLayout(deck, (upper,), np.array([0.17]), ends, (), ())
        crossing = deck.intersection(lower.buffer(1.7, cap_style="flat"))
        features = ((lower, {"class": "service", "access": "no"}),)
        source = SimpleNamespace(height=lambda points: np.zeros(len(points)))
        grid = np.arange(-80, 81, 4)
        ground = BridgeGround(source, *lattice(grid, grid, source.height))
        args = (layout, ((crossing, 4.8, crossing),), features, ground, source)

        result = fit_service_underpass(*args, shapely.Polygon())
        self.assertIsNotNone(result)
        pavement = result.pavement.mesh
        xy, above, below = surface_overlay(result.deck, pavement, crossing)
        clearance = (
            face_height(result.deck, above, xy)
            - SLAB_DEPTH
            - face_height(pavement, below, xy)
        )
        self.assertGreaterEqual(clearance.min(), 4.8)
        low, high = result.retaining_edges
        self.assertTrue(np.any(high - low[:, :, 2] > 2))
        self.assertTrue(np.any(np.isclose(high, low[:, :, 2], atol=2e-6)))
        self.assertIsNone(fit_service_underpass(*args, shapely.box(0, -12, 2, -8)))

        crop = np.arange(-32, 33, 4)
        cropped = BridgeGround(source, *lattice(crop, crop, source.height))
        cropped_args = (*args[:3], cropped, source)
        self.assertIsNone(fit_service_underpass(*cropped_args, shapely.Polygon()))
        requested = []

        def support(bounds):
            requested.append(bounds)
            return ground.vertices, ground.quads

        source.road_terrain = SimpleNamespace(grid_for_bounds=support)
        restored = fit_service_underpass(*cropped_args, shapely.Polygon())
        self.assertIsNotNone(restored)
        self.assertEqual(len(requested), 1)
        self.assertEqual(max(abs(requested[0])), 73.5)
        np.testing.assert_allclose(restored.deck.vertices, result.deck.vertices)
        np.testing.assert_allclose(restored.pavement.mesh.vertices, pavement.vertices)

    def test_loop_crossing_reports_the_underpass_without_its_shared_endpoint(self):
        upper = shapely.LineString([(0, 0), (10, 0)])
        lower = shapely.LineString([(10, 0), (7, 1), (5, -1), (3, -2)])
        routes = (
            (upper, {"class": "service", "brunnel": "bridge", "layer": 1}),
            (lower, {"class": "service"}),
        )
        gaps = unresolved_road_crossings(routes, (), shapely.box(-5, -5, 15, 5))
        [gap] = gaps[id(upper)]
        self.assertEqual(gap.crossings, shapely.Point(6, 0))

    def test_unfitted_closed_service_crossing_preserves_its_light_rail_evidence(self):
        upper = shapely.LineString([(0, 0), (30, 0), (40, 4)])
        lower = shapely.LineString([(10, -5), (10, 5)])
        bridge = {"brunnel": "bridge", "layer": 1}
        service = bridge | {"class": "service", "access": "no", "oneway": 1}
        light_rail = bridge | {"class": "transit", "subclass": "light_rail"}
        continuation = shapely.MultiLineString(
            [[(0, 0), (12, 0), (30, 0)], [(40, 4), (30, 0)]]
        )
        extent = shapely.box(-5, -5, 50, 5)
        for railway, tags, shared in (
            (continuation, light_rail, True),
            (continuation, light_rail | {"layer": 2}, False),
            (shapely.LineString([(0, 0), (30, 0)]), light_rail, False),
        ):
            with self.subTest(railway=railway, tags=tags):
                routes = (upper, service), (lower, {"class": "minor"}), (railway, tags)
                [gap] = unresolved_road_crossings(routes, (), extent)[id(upper)]
                self.assertEqual(gap.crossings, shapely.Point(10, 0))
                self.assertEqual(gap.shared_with_light_rail, shared)

    def test_river_pier_is_seated_in_the_slab_and_embedded_below_the_bed(self):
        deck = shapely.box(0, -3, 65, 3)
        water = shapely.box(12, -9, 29, 9)
        river = WaterBody(water, 4.0, water_class="river")
        elevation = lambda xy: 8.0 + xy @ [0.07, 0.02]
        ground = lambda xy: np.full(len(xy), 4.0)
        top = patch_mesh(deck, elevation, np.zeros(2), 4.0)
        network = RoadBridgeNetwork(
            footprint=deck,
            lower_routes=shapely.Polygon(),
            pier_exclusions=shapely.Polygon(),
            outline_layer=1,
            carriageways=frozenset(),
            outline=None,
            top=top,
            solid=close_surface(top, SLAB_DEPTH),
            ground_anchors=(),
            axes=(shapely.LineString([(0, 0), (65, 0)]),),
        )
        source = SimpleNamespace(
            lat=0.0, lon=0.0, datum=0.0, metres=np.full(2, 111000.0)
        )
        bed = bed_contact_height(source, [river], deck, ground)
        meshes = MeshBuffers()
        draw_road_bridge_network(
            meshes,
            network,
            ground,
            ground,
            shapely.box(-10, -10, 75, 10),
            water=water,
            footing_height=bed,
        )
        points = shapely.get_coordinates(shapely.Point(18, 0).buffer(0.8, quad_segs=3))
        seat = elevation(points).max() - SLAB_DEPTH
        for xy, floor in zip(points, bed(points), strict=True):
            layers = support_height(meshes["bridge deck"], xy)
            self.assertLessEqual(layers.min(), floor - 3.0 + 1e-7)
            self.assertTrue(np.isclose(layers, seat, rtol=0, atol=1e-7).any())
            self.assertLess(seat, elevation(xy[None])[0])
        self.assertAlmostEqual(
            support_height(meshes["bridge deck"], (42, 0)).min(), 3.0
        )

    def test_emitted_slab_stays_closed_when_a_top_edge_rounds_away(self):
        top = Mesh(
            [[128.0, 0, 8], [128.000001, 0, 8], [134, 0, 8], [134, 4, 9], [128, 4, 8]],
            [[0, 1, 4], [1, 2, 3], [1, 3, 4]],
        )
        footprint = shapely.box(128, 0, 134, 4)
        empty = shapely.Polygon()
        network = RoadBridgeNetwork(
            footprint=footprint,
            lower_routes=empty,
            pier_exclusions=empty,
            outline_layer=1,
            carriageways=frozenset(),
            outline=None,
            top=top,
            solid=close_surface(top, SLAB_DEPTH),
            ground_anchors=(footprint.boundary,),
            axes=(),
        )
        meshes = MeshBuffers()
        ground = lambda xy: np.zeros(len(xy))
        draw_road_bridge_network(
            meshes,
            network,
            ground,
            ground,
            footprint.buffer(1).envelope,
            water=empty,
            footing_height=ground,
        )
        self.assertEqual(len(meshes["road"][1]), 2)
        self.assertEqual(len(meshes["bridge deck"][1]), 10)
        panels = np.concatenate(
            [
                np.asarray(vertices, dtype=np.float32)[faces]
                for vertices, faces in meshes.values()
            ]
        )
        legs = panels[:, 1:] - panels[:, :1]
        self.assertTrue(np.any(np.cross(legs[:, 0], legs[:, 1]) != 0.0, axis=1).all())
        _, indices = np.unique(panels.reshape(-1, 3), axis=0, return_inverse=True)
        edges = indices.reshape(-1, 3)[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
        _, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
        np.testing.assert_array_equal(counts, np.full(18, 2))
        self.assertEqual(network.height([[128.000001, 0]])[0], 8.0)
        self.assertEqual(len(network.top.triangles), 3)

    def test_bridge_edge_paint_leaves_the_ground_ties_open(self):
        road = shapely.box(0, -3.5, 32, 3.5)
        ties = tuple(shapely.LineString([(x, -3.5), (x, 3.5)]) for x in (0, 32))
        paint = _bridge_edge_paint(road, ties)
        self.assertEqual(len(shapely.get_parts(paint)), 2)
        self.assertTrue(road.covers(paint))
        self.assertFalse(paint.intersects(shapely.union_all(ties)))
        self.assertFalse(paint.intersects(shapely.LineString([(0, 0), (32, 0)])))

    def test_road_guard_closes_corners_and_short_edges_but_keeps_the_access_open(self):
        vertices = np.array(
            [[0, 0, 7], [0.02, 0, 7.001], [4, 0, 7.2], [4, 5, 7.2], [0, 5, 7]]
        )
        faces = np.array([[0, 1, 4], [1, 2, 3], [1, 3, 4]])
        meshes = MeshBuffers()
        draw_road_guards(
            meshes,
            vertices,
            faces,
            shapely.box(1.75, -0.2, 2.25, 0.05),
            shapely.box(-1, -1, 5, 6),
            0.15,
        )
        height = indexed_surface_elevations(meshes["bridge deck"])
        result = height([[0.01, -0.075], [4.075, -0.075], [2, -0.075]])
        np.testing.assert_allclose(result[:2], np.array([7.0005, 7.2]) + GUARD_HEIGHT_M)
        self.assertTrue(np.isneginf(result[-1]))

    def test_grade_change_includes_a_crease_between_regular_stations(self):
        axis = shapely.LineString([(0, 0), (12, 0)])
        xy = np.array([(0, -1), (5.1, -1), (12, -1), (0, 1), (5.1, 1), (12, 1)])
        faces = np.array([(0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4)])
        lookup = shapely.STRtree(shapely.polygons(xy[faces]))
        rows, _ = _axis_grade_change(xy, faces, lookup, axis, 2.0)
        heights = 0.08 * np.maximum(xy[:, 0] - 5.1, 0)
        self.assertAlmostEqual(float(abs(rows @ heights).max()), 0.08 / 2)

    def test_adjacent_bridgeheads_share_terrain_with_both_deck_profiles(self):
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        axis = np.arange(-70.0, 16.0, 5.0)
        vertices, quads = lattice(axis, np.arange(-10.0, 11.0, 5.0), height)
        ground = BridgeGround(source, vertices, quads)
        inputs = []
        for ymin, ymax, shift in ((-4, -0.15, 0.0), (0.15, 4, 0.7)):
            y = (ymin + ymax) / 2
            span = shapely.LineString([(-60, y), (0, y)])
            gates = tuple(shapely.LineString([(x, ymin), (x, ymax)]) for x in (-60, 0))
            extensions = (
                shapely.LineString([(-55, y), (-60, y)]),
                shapely.LineString([(-5, y), (0, y)]),
            )
            raw = patch_mesh(
                shapely.box(-60, ymin, 0, ymax),
                lambda xy, shift=shift: height(xy) + shift,
                np.zeros(2),
                4.0,
            )
            profile = bridge_surface_problem(
                raw, (span,), np.array([0.085]), gates, (), (), ground, source
            )
            inputs.append((profile, gates, extensions, 0.085))
        decks, banks = fit_coupled_bridgeheads(inputs, ground, shapely.Polygon())
        self.assertEqual(len(banks), 2)
        points = np.array([[0, -2], [0, 2]])
        bank = next(
            bank for bank in banks if bank.footprint.covers(shapely.Point(0, 0))
        )
        land = indexed_surface_elevations((bank.mesh.vertices, bank.mesh.triangles))
        at_deck = [
            indexed_surface_elevations((deck.vertices, deck.triangles))(xy[None])[0]
            for deck, xy in zip(decks, points, strict=True)
        ]
        np.testing.assert_allclose(land(points), at_deck, atol=1e-7, rtol=0)

    def test_one_deck_shares_its_landing_terrain_and_keeps_the_stock_seam(self):
        height = lambda xy: 0.05 * np.maximum(xy[:, 0] - 13, 0)
        source = SimpleNamespace(height=height)
        vertices, quads = lattice(np.arange(-65, 31, 5), np.arange(-10, 11, 5), height)
        ground = BridgeGround(source, vertices, quads)
        raw = patch_mesh(
            shapely.box(-55, -4, 0, 4), lambda xy: np.ones(len(xy)), [0, 0], 2.5
        )
        seam = shapely.LineString([(-55, -4), (-55, 4)])
        landings = (
            shapely.LineString([(0, -4), (0, -1)]),
            shapely.LineString([(0, 1), (0, 4)]),
        )
        courses = tuple(shapely.LineString([(-55, y), (0, y)]) for y in (-2.5, 2.5))
        problem = bridge_surface_problem(
            raw,
            courses,
            np.array([0.085, 0.085]),
            (seam, *landings),
            (),
            (),
            ground,
            source,
            locked_contacts=(seam,),
        )
        (deck,), (ground_patch,) = fit_coupled_bridgeheads(
            ((problem, landings, courses, 0.085),), ground, shapely.Polygon()
        )
        deck_height = indexed_surface_elevations((deck.vertices, deck.triangles))
        mesh = ground_patch.mesh
        ground_height = indexed_surface_elevations((mesh.vertices, mesh.triangles))
        contacts = np.array([(0, y) for y in (-4, -2.4, -1, 1, 2.4, 4)])
        np.testing.assert_allclose(
            ground_height(contacts), deck_height(contacts), atol=1e-7
        )
        np.testing.assert_allclose(
            deck_height(np.array([[-55, -3], [-55, 3]])), 1, atol=1e-7
        )
        self.assertLess(deck_height(contacts).max(), 0.99)

        protected = shapely.box(11, 2, 28, 15)
        self.assertGreater(ground_patch.footprint.intersection(protected).area, 0)
        inputs = ((problem, landings, courses, 0.085),)
        (deck,), (clipped,) = fit_coupled_bridgeheads(inputs, ground, protected)
        self.assertEqual(clipped.footprint.intersection(protected).area, 0)
        deck_height = indexed_surface_elevations((deck.vertices, deck.triangles))
        mesh = clipped.mesh
        clipped_height = indexed_surface_elevations((mesh.vertices, mesh.triangles))
        np.testing.assert_allclose(
            clipped_height(contacts), deck_height(contacts), atol=1e-7
        )
        probes = np.array([(11, 3), (11, 4), (12.4, 2), (15, 2), (17.6, 2), (23.1, 2)])
        np.testing.assert_allclose(
            clipped_height(probes), ground.height(probes), atol=1e-7
        )
        self.assertIsNone(
            fit_coupled_bridgeheads(inputs, ground, shapely.box(-1, 2, 12, 5))
        )

    def test_shared_shore_fit_preserves_clearance_above_a_sloped_ramp(self):
        height = lambda xy: np.zeros(len(xy))
        source = SimpleNamespace(height=height)
        axis = np.arange(-5.0, 126.0, 5.0)
        vertices, quads = lattice(axis, np.arange(-10.0, 11.0, 5.0), height)
        ground = BridgeGround(source, vertices, quads)
        deck_area = shapely.box(0, -3, 120, 3)
        crossing = shapely.box(48.5, -5.5, 62.5, 4.75)
        surface = patch_mesh(deck_area, height, np.zeros(2), 6)
        ramp = patch_mesh(crossing, lambda xy: 0.5 + 0.1 * xy[:, 1], np.zeros(2), 4)
        axes = [shapely.LineString([(0, 0), (120, 0)])]
        ports = [shapely.LineString([(x, -3), (x, 3)]) for x in (0, 120)]

        def unavailable_objective(*args, **kwargs):
            if kwargs.get("optimize", True):
                return None
            return _solve_bridge_surface(*args, **kwargs)

        for optimize, solve in (
            (False, _solve_bridge_surface),
            (True, _solve_bridge_surface),
            (True, unavailable_objective),
        ):
            with (
                self.subTest(optimize=optimize, solve=solve.__name__),
                patch(
                    "outshine.architecture.transport.road_bridge_networks._solve_bridge_surface",
                    side_effect=solve,
                ) as solver,
            ):
                deck = fit_bridge_surface(
                    surface,
                    axes,
                    np.array([0.16]),
                    ports,
                    (),
                    (),
                    ground,
                    source,
                    clearance_floors=((ramp, crossing, 4.95),),
                    optimize=optimize,
                )
                self.assertEqual(
                    [
                        call.kwargs.get("optimize", True)
                        for call in solver.call_args_list
                    ],
                    [False, True] if optimize else [False],
                )
                self.assertIsNotNone(deck)
                xy, upper, lower = surface_overlay(deck, ramp, crossing)
                difference = face_height(deck, upper, xy) - face_height(ramp, lower, xy)
                self.assertGreaterEqual(difference.min() - SLAB_DEPTH, 4.95 - 2e-6)
                contacts = np.isin(deck.vertices[:, 0], [0.0, 120.0])
                np.testing.assert_allclose(deck.vertices[contacts, 2], 0.0, atol=2e-6)

    def test_bridge_opening_includes_ground_grade_breaks_inside_crossing(self):
        def height(xy):
            return np.interp(xy[:, 0], [0, 2, 5, 8, 10], [0, 0, 0.5, 0, 0])

        source = SimpleNamespace(height=height)
        vertices, quads = lattice([0, 2, 5, 8, 10], [0, 10], height)
        ground = BridgeGround(source, vertices, quads)
        clearance = 4.8
        crossing = shapely.box(2, 1, 8, 1.9)
        xy = np.array([(0, 0), (10, 0), (10, 10), (0, 10)])
        faces = np.array([(0, 1, 2), (0, 2, 3)])
        axes = [shapely.LineString([(0, 5), (10, 5)])]
        anchors = [shapely.LineString([(x, 0), (x, 10)]) for x in (0, 10)]

        def fit(elevation):
            return fit_bridge_surface(
                Mesh(np.c_[xy, np.full(len(xy), elevation)], faces),
                axes,
                np.array([0.10]),
                anchors,
                ((crossing, clearance, crossing),),
                (),
                ground,
                source,
            )

        self.assertIsNone(fit(clearance + SLAB_DEPTH + 0.4))
        self.assertIsNotNone(fit(clearance + SLAB_DEPTH + 0.7))

    def test_upper_road_spans_the_lower_road_deck_without_cutting_ground_rail(self):
        start, finish = (-120.0, 0.0), (120.0, 0.0)
        ground_rail = shapely.LineString([(-42, -45), (42, 45)])
        lower_footprint = shapely.box(-8, -40, 8, 40)
        lower_axis = shapely.LineString([(0, -39), (0, 39)])
        upper_axis = shapely.LineString([start, finish])
        lower_tags = {"class": "secondary", "brunnel": "bridge", "layer": 1}
        upper_tags = lower_tags | {"layer": 2}
        rail_tags = {"class": "rail", "subclass": "rail"}
        features = [
            (
                "transportation",
                lower_footprint,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            ("transportation", lower_axis, lower_tags),
            ("transportation", upper_axis, upper_tags),
            ("transportation", ground_rail, rail_tags),
        ]
        ground = lambda xy: np.zeros(len(xy))
        approaches = {
            (2, start): BridgeApproach(np.array([start, (-145, 0)]), True, True),
            (2, finish): BridgeApproach(np.array([finish, (145, 0)]), True, True),
        }
        source = SimpleNamespace(
            features=features,
            height=ground,
            road_bridge_context=(approaches, [(ground_rail, rail_tags)]),
        )
        [lower] = local_viaducts(features, shapely.box(-150, -150, 150, 150), ground)
        world = assemble(source, 150, [lower])
        [upper] = world.architecture.road_bridges

        centre = upper.sections.mean(axis=1)
        np.testing.assert_allclose(upper.height(centre[[0, -1]]), 0, atol=1e-6)
        panels = upper.top.vertices[upper.top.triangles]
        area = shapely.polygons(panels[:, :, :2])
        for corridor, height in (
            (lower.pavement, 4.8),
            (lower.footprint.difference(lower.pavement), LOWER_CLEARANCE["path"]),
        ):
            probes, owner = shapely.get_coordinates(
                shapely.intersection(area, corridor), return_index=True
            )
            weights = triangle_weights(panels[owner, :, :2], probes)
            top = (weights * panels[owner, :, 2]).sum(axis=1)
            clearance = top - SLAB_DEPTH - lower.height(probes)
            self.assertGreaterEqual(clearance.min(), height)
        self.assertTrue(upper.pier_exclusions.covers(lower.footprint))
        shared = lower.pavement.intersection(upper.footprint).intersection(ground_rail)
        self.assertGreater(shared.length, 1.0)
        probes = shapely.get_coordinates(shapely.segmentize(shared, 0.25))
        ballast = indexed_surface_elevations(world["rail ballast"])(probes)
        self.assertTrue(np.isfinite(ballast).all())
        self.assertGreaterEqual(
            np.min(lower.soffit(probes) - ballast - RAIL_TOP_ABOVE_BED),
            LOWER_CLEARANCE["rail"] - 1e-6,
        )

        broad = replace(lower, footprint=shapely.box(-40, -60, 40, 60))
        self.assertFalse(assemble(source, 150, [broad]).architecture.road_bridges)

    def test_crossing_clearance_includes_an_interior_deck_crest(self):
        surface = Mesh(
            np.array([(0, 0, 4), (8, 0, 4), (8, 6, 4), (0, 6, 4), (4, 3, 5)]),
            np.array([(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)]),
        )
        panels = shapely.box([2, 9], [1, 1], [6, 10], [5, 5])
        np.testing.assert_array_equal(
            _maximum_mesh_heights(surface, panels), [5, -np.inf]
        )

    def test_two_bridges_without_outlines_cross_the_same_ground_road(self):
        tags = {"class": "secondary", "brunnel": "bridge"}
        axes = (
            shapely.LineString([(0, -108), (0, 108)]),
            shapely.LineString([(-145, 0), (145, 0)]),
        )
        ground_axis = shapely.LineString([(-65, -65), (65, 65)])
        surface = {"class": "secondary"}
        approaches = {
            (layer, point): BridgeApproach(
                np.array([point, np.asarray(point) * 1.2]), True, True
            )
            for layer, axis in enumerate(axes, 1)
            for point in axis.coords
        }
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", axes[1], tags | {"layer": 2, "id": 2}),
                ("transportation", axes[0], tags | {"layer": 1, "id": 1}),
                ("transportation", ground_axis, surface),
            ],
            road_bridge_context=(approaches, ((ground_axis, surface),)),
        )
        world = assemble(source, 180)
        lower, upper = world.architecture.road_bridges
        self.assertEqual((lower.outline_layer, upper.outline_layer), (1, 2))
        xy, high, low = surface_overlay(
            upper.top, lower.top, upper.footprint.intersection(lower.footprint)
        )
        self.assertGreater(len(xy), 0)
        headroom = face_height(upper.top, high, xy) - face_height(lower.top, low, xy)
        self.assertGreaterEqual(headroom.min() - SLAB_DEPTH, 4.8)
        self.assertTrue(upper.pier_exclusions.covers(lower.footprint))
        pavement = indexed_surface_elevations(world["road"])
        lower_height = lower.height([[0, 0]])[0]
        self.assertAlmostEqual(pavement([[0, 0]])[0], upper.height([[0, 0]])[0])
        self.assertAlmostEqual(
            pavement([[0, 0]], ceiling=lower_height + 0.001)[0], lower_height
        )
        self.assertTrue(
            np.isfinite(
                indexed_surface_elevations(world.ground_pavement("road"))([[0, 0]])[0]
            )
        )
        network = RoadBridgeNetwork(
            lower.footprint,
            lower.lower_routes,
            lower.pier_exclusions,
            lower.outline_layer,
            lower.carriageways,
            None,
            lower.top,
            close_surface(lower.top, SLAB_DEPTH),
            (),
            (axes[0],),
            ground_replacements=lower.ground_replacements,
        )
        over_network = assemble(
            source, 180, planned_road_connections=(FittedRoadConnection(network, ()),)
        )
        (mounted,) = over_network.architecture.road_bridges
        np.testing.assert_allclose(mounted.top.vertices, upper.top.vertices)

    def test_two_one_way_ramps_merge_on_one_deck_over_an_independent_road(self):
        west, northwest, east = (-90.0, -30.0), (-90.0, 30.0), (110.0, 0.0)
        node = (0.0, 0.0)
        outward = np.array([-3.0, -1.0]) / np.sqrt(10.0)
        lateral = outward[::-1] * [-1, 1]
        merge = west + 67.0 * outward
        ground_merge = shapely.LineString(
            [
                merge - 11 * outward + 7 * lateral,
                merge - 5.5 * outward + 0.2 * lateral,
                merge,
            ]
        )
        axes = (
            shapely.LineString([west, (-35, -16), node]),
            shapely.LineString([northwest, (-35, 16), node]),
            shapely.LineString([node, east]),
        )
        approaches = {
            (1, west): BridgeApproach(
                np.array([west, merge, west + 92.0 * outward]), True, False
            ),
            (1, northwest): BridgeApproach(
                np.array([northwest, (-120.0, 40.0)]), True, False
            ),
            (1, east): BridgeApproach(np.array([east, (140.0, 0.0)]), False, True),
        }
        lower = shapely.LineString([(24.0, -23.0), (24.0, 23.0)])
        attributes = {"class": "primary", "oneway": 1, "brunnel": "bridge", "layer": 1}
        lower_attributes = {"class": "minor"}
        outline = shapely.box(-94, -35, 112, 35)
        candidate = SimpleNamespace(
            footprint=outline,
            outline_layer=1,
            carriageways=frozenset(map(id, axes)),
        )

        def ground(xy):
            return np.asarray(xy) @ [0.005, 0.002]

        scene = SimpleNamespace(
            features=[
                *(("transportation", line, attributes) for line in axes),
                ("transportation", lower, lower_attributes),
                ("transportation", ground_merge, lower_attributes),
                ("transportation", outline, {"class": "bridge", "layer": 1}),
            ],
            height=ground,
            road_bridge_context=(
                approaches,
                [(lower, lower_attributes), (ground_merge, lower_attributes)],
            ),
        )
        meshes = assemble(scene, 185.0, viaducts=[candidate])
        [deck] = meshes.architecture.bridge_networks
        self.assertEqual(len(deck.ground_anchors), 3)
        self.assertEqual(deck.carriageways, candidate.carriageways)
        port = np.array([node])
        for road in axes:
            distances = np.linspace(0, road.length, 60)
            along = shapely.get_coordinates(
                shapely.line_interpolate_point(road, distances)
            )
            elevation = deck.height(along)
            self.assertTrue(np.isfinite(elevation).all())
            grades = np.diff(elevation) / np.diff(distances)
            self.assertLessEqual(np.max(abs(grades)), 0.10 + 1e-6)
            end = 0 if road.coords[0] == node else -1
            self.assertAlmostEqual(elevation[end], deck.height(port)[0])
        cross = np.array([[24.0, 0.0]])
        self.assertGreaterEqual(
            deck.height(cross)[0] - ground(cross)[0] - SLAB_DEPTH, 4.8
        )
        seam = np.array([west + 65.0 * outward])
        np.testing.assert_allclose(deck.height(seam), ground(seam), atol=1e-6)

    def test_network_keeps_lane_dashes_through_fragments_and_clear_of_the_fork(self):
        west, split, fork = (-125, 0), (-61, 0), (0, 0)
        main, ramp = (125, -31), (115, 33)
        trunk = {"class": "trunk", "oneway": 1, "brunnel": "bridge", "layer": 1}
        roads = (
            (shapely.LineString([west, split]), trunk),
            (shapely.LineString([split, fork]), trunk),
            (shapely.LineString([fork, main]), trunk),
            (shapely.LineString([fork, ramp]), trunk | {"ramp": 1, "lanes": "1"}),
        )
        approaches = {
            (1, west): BridgeApproach(np.array([west, (-166, 0)]), True, False),
            (1, main): BridgeApproach(np.array([main, (164, -41)]), False, True),
            (1, ramp): BridgeApproach(np.array([ramp, (155, 44)]), False, True),
        }
        crossing = shapely.LineString([(-50, -30), (-50, 30)])
        lower = {"class": "minor"}
        outline = shapely.box(-127, -35, 127, 36)
        source = SimpleNamespace(
            features=[
                *(("transportation", axis, tags) for axis, tags in roads),
                ("transportation", crossing, lower),
            ],
            height=lambda xy: np.zeros(len(xy)),
            road_bridge_context=(approaches, [(crossing, lower)]),
        )
        ownership = SimpleNamespace(
            footprint=outline,
            outline_layer=1,
            carriageways=frozenset(id(axis) for axis, _ in roads),
        )
        world = assemble(source, 175, viaducts=[ownership])
        [deck] = world.architecture.bridge_networks
        paint = indexed_surface_elevations(world["pavement paint"])
        asphalt = indexed_surface_elevations(world["road"])
        stations = np.arange(-100.13, -25.0, 0.29)
        phase = (stations - deck.axes[0].coords[0][0]) % DASH_PITCH_M
        safe = (
            (0.01 < phase)
            & (phase < DASH_PITCH_M - 0.01)
            & (abs(phase - DASH_M) > 0.01)
        )
        xy = np.c_[stations[safe], np.zeros(safe.sum())]
        z = paint(xy)
        marked = phase[safe] < DASH_M
        np.testing.assert_array_equal(np.isfinite(z), marked)
        np.testing.assert_allclose(z[marked] - asphalt(xy[marked]), 0.008)
        self.assertFalse(np.isfinite(paint([fork, (1, -0.25)])).any())
        at = np.linspace(50, 90, 81)
        self.assertFalse(np.isfinite(paint(np.c_[at, at * ramp[1] / ramp[0]])).any())
        self.assertTrue(np.isfinite(paint(np.c_[at, at * main[1] / main[0]])).any())

    def test_bridge_component_keeps_the_mapped_fork_outside_the_render_crop(self):
        west, junction = (-64.0, 0.0), (92.0, 0.0)
        east, northeast = (155.0, -22.0), (146.0, 39.0)
        first = shapely.LineString([west, junction])
        lower = shapely.LineString([(0, -40), (0, 40)])
        tags = {"class": "primary", "oneway": 1, "brunnel": "bridge", "layer": 1}
        road = {"class": "minor"}
        domain = ("land", 1, "bridge", "", False)
        xy = {}
        nodes = {}
        for i, place in enumerate((west, junction, east, northeast), start=1):
            node = RouteNode((WORLD_CELLS // 2 + 1000 * i, WORLD_CELLS // 2), domain)
            xy[geography(node.point)] = place
            nodes[place] = node
        attributes = RouteAttributes(
            "primary", domain, (1,), frozenset({"motor"}), tuple(tags.items())
        )
        graph = SimpleNamespace(
            bridge_road_paths=tuple(
                RoutePath(((14, 8192, 8192), i), attributes, (nodes[a], nodes[b]))
                for i, (a, b) in enumerate(
                    ((west, junction), (junction, east), (junction, northeast))
                )
            )
        )
        source = SimpleNamespace(
            features=[("transportation", first, tags), ("transportation", lower, road)],
            height=lambda p: np.zeros(len(p)),
            metric=lambda lon, lat: np.array(
                [xy[point] for point in zip(lon, lat, strict=True)]
            ),
            road_bridge_graph=graph,
            road_bridge_context=(
                {
                    (1, west): BridgeApproach(np.array([west, (-105, 0)]), True, False),
                    (1, east): BridgeApproach(
                        np.array([east, (192, -33)]), False, True
                    ),
                    (1, northeast): BridgeApproach(
                        np.array([northeast, (177, 61)]), False, True
                    ),
                },
                [(lower, road)],
            ),
        )
        model = assemble(source, 80.0)
        [deck] = model.architecture.bridge_networks
        self.assertEqual(len(deck.axes), 3)
        self.assertEqual(len(deck.ground_anchors), 3)
        self.assertEqual(deck.carriageways, frozenset({id(first)}))
        self.assertIn("pavement paint", model)
        self.assertGreaterEqual(deck.height([[0.0, 0.0]])[0] - SLAB_DEPTH, 4.80)
        self.assertFalse(model.architecture.road_crossing_gaps)
        rendered = np.asarray(model["bridge deck"][0])
        self.assertLessEqual(np.abs(rendered[:, :2]).max(), 80.0)

    def test_bridge_component_spans_source_way_splits_without_a_fork(self):
        west, join, east = (-44.0, 0.0), (0.0, 0.0), (44.0, 0.0)
        tags = {"class": "primary", "oneway": 1, "brunnel": "bridge", "layer": 1}
        domain = ("land", 1, "bridge", "", False)
        nodes = tuple(
            RouteNode((WORLD_CELLS // 2 + 1000 * i, WORLD_CELLS // 2), domain)
            for i in range(3)
        )
        points = dict(
            zip((geography(node.point) for node in nodes), (west, join, east))
        )
        attributes = RouteAttributes(
            "primary", domain, (1,), frozenset({"motor"}), tuple(tags.items())
        )
        paths = tuple(
            RoutePath(((14, 8192, 8192), i), attributes, pair)
            for i, pair in enumerate(pairwise(nodes))
        )
        first = shapely.MultiLineString([[west, (-20, 0)], [(-20, 0), join]])
        second = shapely.LineString([join, east])
        lower = shapely.LineString([(6, -35), (6, 35)])
        lower_tags = {"class": "minor"}
        source = SimpleNamespace(
            features=[
                ("transportation", first, tags),
                ("transportation", second, tags),
                ("transportation", lower, lower_tags),
            ],
            height=lambda p: np.zeros(len(p)),
            metric=lambda lon, lat: np.array(
                [points[point] for point in zip(lon, lat, strict=True)]
            ),
            road_bridge_graph=SimpleNamespace(bridge_road_paths=paths),
            road_bridge_context=(
                {
                    (1, west): BridgeApproach(np.array([west, (-140, 0)]), True, False),
                    (1, east): BridgeApproach(np.array([east, (140, 0)]), False, True),
                },
                [(lower, lower_tags)],
            ),
        )
        model = assemble(source, 115.0)
        (deck,) = model.architecture.bridge_networks
        self.assertEqual(deck.carriageways, frozenset({id(first), id(second)}))
        self.assertEqual(len(deck.ground_anchors), 2)
        route = np.c_[np.linspace(-44, 44, 177), np.zeros(177)]
        self.assertTrue(np.isfinite(deck.height(route)).all())
        self.assertGreaterEqual(deck.height([[6.0, 0.0]])[0] - SLAB_DEPTH, 4.8)

    def test_split_bridge_deck_reaches_both_arms_of_a_ground_fork(self):
        road = {"class": "primary", "oneway": 1}
        bridge = road | {"brunnel": "bridge", "layer": 1}
        tile = layer(
            way(1, [(1, 16), (6, 16)], road),
            way(2, [(6, 16), (12, 16)], bridge),
            way(3, [(12, 16), (22, 16)], bridge),
            way(4, [(22, 16), (30, 16)], road),
            way(5, [(22, 16), (30, 20)], road | {"ramp": 1}),
            way(6, [(13, 7), (13, 25)], {"class": "minor"}),
            extent=32,
        )
        graph = route_graph({WEST: tile})
        (fork,) = graph.road_bridge_forks
        centre = np.asarray(geography(fork.ground.point))

        def project(lon, lat):
            return 24_000 * (np.column_stack((lon, lat)) - centre)

        features = {}
        for path in graph.paths:
            line = shapely.LineString(
                project(*np.asarray([geography(node.point) for node in path.nodes]).T)
            )
            features[path.source[1]] = line, dict(path.attributes.tags)
        source = SimpleNamespace(
            features=[
                ("transportation", line, tags) for line, tags in features.values()
            ],
            height=lambda points: np.zeros(len(points)),
            metric=project,
            road_bridge_graph=graph,
            road_bridge_context=(
                mapped_approaches(graph, project),
                tuple(row for row in features.values() if not row[1].get("brunnel")),
            ),
        )
        (deck,) = assemble(source, 370).architecture.bridge_networks
        self.assertEqual(len(deck.ground_anchors), 3)
        self.assertEqual(deck.carriageways, {id(features[i][0]) for i in (2, 3)})
        for axis in deck.axes:
            points = shapely.get_coordinates(shapely.segmentize(axis, 0.25))[1:-1]
            heights = deck.height(points)
            self.assertTrue(np.isfinite(heights).all())
            grades = abs(np.diff(heights)) / np.linalg.norm(
                np.diff(points, axis=0), axis=1
            )
            self.assertLessEqual(grades.max(), 0.10001)
        crossing = features[3][0].intersection(features[6][0])
        self.assertGreaterEqual(deck.height(crossing.coords)[0] - SLAB_DEPTH, 4.8)
        for gate in deck.ground_anchors:
            np.testing.assert_allclose(deck.height(gate.centroid.coords), 0, atol=1e-7)

    def test_ground_approach_connects_to_two_bridge_arms(self):
        road = {"class": "secondary", "oneway": 1}
        bridge = road | {"brunnel": "bridge", "layer": 1}
        tile = layer(
            way(1, [(1, 16), (6, 16)], road),
            way(2, [(6, 16), (20, 16)], bridge),
            way(3, [(6, 16), (20, 21)], bridge | {"class": "tertiary"}),
            way(4, [(20, 16), (30, 16)], road),
            way(5, [(20, 21), (30, 25)], road | {"class": "tertiary"}),
            way(6, [(13, 7), (13, 25)], {"class": "minor"}),
            way(7, [(3, 12), (3, 20)], {"class": "path", "subclass": "footway"}),
            way(8, [(11, 8), (11, 25)], {"class": "rail", "layer": -2}),
            extent=32,
        )
        graph = route_graph({WEST: tile})
        (entrance,) = [port for port in graph.portals if port.second_structure_next]
        self.assertIn(
            (entrance.ground, entrance.structure), set(graph.connections("motor"))
        )
        centre = np.asarray(geography(entrance.ground.point))

        def project(lon, lat):
            return 24_000 * (np.column_stack((lon, lat)) - centre)

        features = {
            path.source[1]: (
                shapely.LineString(
                    project(
                        *np.asarray([geography(node.point) for node in path.nodes]).T
                    )
                ),
                dict(path.attributes.tags),
            )
            for path in graph.paths
        }
        branch_origin = features[1][0].interpolate(0.3, normalized=True)
        branch_port = np.asarray(branch_origin.coords[0]) + [0, 0.25]
        branch = shapely.LineString([branch_port, branch_port + [0, 45]])
        features[9] = branch, {"class": "minor", "id": 9}
        context = tuple(
            row
            for row in features.values()
            if not row[1].get("brunnel") and not row[1].get("layer", 0)
        )
        source = SimpleNamespace(
            features=[
                ("transportation", line, tags) for line, tags in features.values()
            ],
            height=lambda points: np.zeros(len(points)),
            metric=project,
            road_bridge_graph=graph,
            road_bridge_context=(mapped_approaches(graph, project), context),
            optimize_bridge_surfaces=False,
        )
        model = assemble(source, 285)
        (deck,) = model.architecture.bridge_networks
        self.assertEqual(len(deck.ground_anchors), 3)
        self.assertEqual(deck.carriageways, {id(features[i][0]) for i in (2, 3)})
        for i in (2, 3):
            point = features[i][0].intersection(features[6][0])
            self.assertGreaterEqual(deck.height(point.coords)[0] - SLAB_DEPTH, 4.8)
        self.assertEqual(len(deck.ground_seams), 3)
        for seam in deck.ground_seams:
            np.testing.assert_allclose(
                deck.height(shapely.get_coordinates(shapely.segmentize(seam, 0.2))),
                0,
                atol=2e-6,
            )
        crossing = features[1][0].intersection(features[7][0])
        self.assertTrue(deck.ground_pavement.covers(crossing))
        self.assertFalse(deck.lower_routes.covers(crossing))
        self.assertTrue(deck.pier_exclusions.covers(crossing))
        junction = shapely.Point(branch_port)
        self.assertTrue(deck.ground_pavement.covers(junction))
        self.assertFalse(deck.lower_routes.covers(junction))
        self.assertTrue(deck.pier_exclusions.covers(junction))
        road_height = indexed_surface_elevations(model["road"])
        stations = np.linspace(0.01, branch.length - 0.01, 101)
        samples = shapely.get_coordinates(
            shapely.line_interpolate_point(branch, stations)
        )
        heights = road_height(samples)
        self.assertTrue(np.isfinite(heights).all())
        self.assertLessEqual(
            np.max(abs(np.diff(heights) / np.diff(stations))), 0.16 + 2e-6
        )
        cutting = features[2][0].intersection(features[8][0])
        self.assertTrue(deck.pier_exclusions.covers(cutting))
        self.assertFalse(deck.lower_routes.covers(cutting))
        for anchor in deck.ground_anchors:
            np.testing.assert_allclose(
                deck.height(anchor.centroid.coords), 0, atol=1e-7
            )

        source.features = [
            row for row in source.features if row[1] is not features[6][0]
        ]
        source.road_bridge_context = (
            source.road_bridge_context[0],
            tuple(row for row in context if row[0] is not features[6][0]),
        )
        track = features[8][0]
        xy = np.asarray(track.coords)
        floor_points = np.stack((xy + [-2, 0], xy + [2, 0]), axis=1)
        floor_elevation = -4.75
        floors = np.dstack((floor_points, np.full((2, 2), floor_elevation)))
        footprint = track.buffer(2, cap_style="flat")
        bore = TerrainTunnel(
            footprint, footprint, floors, np.array([[0, 2, 1], [1, 2, 3]]), None, 4.7
        )
        tunnels = (RailTunnel(bore, (), frozenset()),)
        axis = np.arange(-285, 286, dtype=float)
        vertices, quads = lattice(axis, axis, source.height)

        def plan(clearances=None):
            return plan_road_bridge_networks(
                source,
                vertices,
                quads,
                (),
                (),
                shapely.Polygon(),
                extent=shapely.box(-285, -285, 285, 285),
                rail_clearances=clearances,
            )

        self.assertFalse(plan())
        source.transport_graph = graph
        source.rail_tunnel_graph = graph
        with patch(
            "outshine.world.ground_contacts.plan_rail_cut_bores", return_value=tunnels
        ):
            world = assemble(source, 285)
        (bridge_over_cut,) = world.architecture.bridge_networks
        for i in (2, 3):
            point = features[i][0].intersection(track)
            self.assertTrue(bridge_over_cut.footprint.covers(point))
            self.assertTrue(bridge_over_cut.pier_exclusions.covers(point))
            self.assertGreaterEqual(
                bridge_over_cut.height(point.coords)[0] - SLAB_DEPTH - floor_elevation,
                bore.clearance + LINING_DEPTH - 1e-7,
            )
        _, road_heights, rail_heights = surface_overlay(
            bridge_over_cut.top, Mesh(floors.reshape(-1, 3), bore.faces), footprint
        )
        self.assertGreater(len(road_heights), 0)
        self.assertGreaterEqual(
            np.min(road_heights - SLAB_DEPTH - rail_heights),
            bore.clearance + LINING_DEPTH - 1e-7,
        )
        self.assertEqual(len(bridge_over_cut.ground_seams), 3)
        source.features.append(
            ("transportation", track, features[8][1] | {"layer": -3})
        )
        self.assertFalse(plan(RoadBridgeRailClearances(source.features, tunnels)))
        source.features.pop()
        source.features.append(
            ("transportation", translate(track, xoff=0.8), features[8][1])
        )
        self.assertFalse(plan(RoadBridgeRailClearances(source.features, tunnels)))

    def test_restricted_busway_fits_opposing_one_way_branches_with_clipped_approaches(
        self,
    ):
        ground = ("land", 0, "", "", False)
        bridge = ("land", 1, "bridge", "", False)
        tags = {"class": "busway", "access": "no", "surface": "paved"}
        ways = (
            (bridge, (-106, 0), (0, 0), (1, -1)),
            (bridge, (0, 0), (92, -23), (1,)),
            (bridge, (96, 24), (0, 0), (1,)),
            (ground, (-184, 0), (-106, 0), (1, -1)),
            (ground, (92, -23), (172, -43), (1,)),
            (ground, (176, 44), (96, 24), (1,)),
        )
        paths, features, xy = [], [], {}
        for number, (domain, start, end, travel) in enumerate(ways):
            pair = []
            for point in (start, end):
                x, y = point
                grid = WORLD_CELLS // 2 + 100 * x, WORLD_CELLS // 2 - 100 * y
                cut = ("tile-edge", grid) if x < -150 or x > 150 else None
                node = RouteNode(grid, domain, cut)
                pair.append(node)
                xy[geography(node.point)] = point
            props = tags.copy()
            if domain == bridge:
                props.update(brunnel="bridge", layer=1)
            if len(travel) == 1:
                props["oneway"] = 1
            attrs = RouteAttributes(
                "busway", domain, travel, frozenset(), tuple(props.items())
            )
            paths.append(RoutePath(((14, 8192, 8192), number), attrs, tuple(pair)))
            features.append(("transportation", shapely.LineString([start, end]), props))
        graph = RouteGraph(tuple(paths), (), (), (), route_portals(paths))
        crossing = shapely.LineString([(-51, -25), (-51, 25)])
        road = {"class": "minor"}

        def project(lon, lat):
            return np.asarray([xy[point] for point in zip(lon, lat, strict=True)])

        portals = mapped_carriageway_approaches(graph, project, "busway")
        self.assertEqual(
            {point: (port.entry, port.exit) for (_, point), port in portals.items()},
            {
                (-106, 0): (True, True),
                (92, -23): (False, True),
                (96, 24): (True, False),
            },
        )
        self.assertEqual(tuple(graph.connections("bus")), ())
        source = SimpleNamespace(
            features=[*features, ("transportation", crossing, road)],
            road_bridge_graph=graph,
            road_bridge_context=({}, [(crossing, road)]),
            busway_bridge_approaches=portals,
            height=lambda xy: np.zeros(len(xy)),
            metric=project,
        )
        world = assemble(source, 180)
        [deck] = world.architecture.bridge_networks
        for axis in deck.axes:
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    axis, np.linspace(0.001, axis.length - 0.001, 81)
                )
            )
            self.assertTrue(np.isfinite(deck.height(points)).all())
        over_road = [[-51, -3.0], [-51, 0], [-51, 3.0]]
        self.assertGreaterEqual(min(deck.height(over_road)) - SLAB_DEPTH, 4.8)
        self.assertFalse(world.architecture.road_crossing_gaps)

    def test_parallel_bridgeheads_share_a_grade_tie_without_joining_their_axes(self):
        def corridor(y, end):
            axis = shapely.LineString([(0, y), (end, y)])
            pads = (
                shapely.LineString([(30, y), (0, y)]),
                shapely.LineString([(70, y), (end, y)]),
            )
            anchors = tuple(
                shapely.LineString([(x, y - 2), (x, y + 2)]) for x in (0, end)
            )
            return BridgeLayout(
                shapely.box(0, y - 2, end, y + 2),
                (axis,),
                np.array([0.10]),
                anchors,
                tuple(shapely.Point(x, y) for x in (30, 70)),
                pads,
            )

        road = corridor(0, 100)
        busway = corridor(3.6, 104)
        pairs = shared_bridgeheads(road, busway)
        self.assertEqual(pairs, ((0, 0), (1, 1)))
        deck, _ = shared_carriageway_deck(road, busway, pairs)
        self.assertEqual(deck.footprint.bounds, (0.0, -2.0, 100.0, 5.6))
        self.assertTrue(deck.axes[0].disjoint(deck.axes[1]))
        self.assertTrue(deck.footprint.boundary.covers(shapely.union_all(deck.anchors)))

    def test_curved_single_lane_deck_connects_both_ends_above_surface_tram(self):
        start, finish = (-95.0, -8.0), (98.0, 12.0)
        west, east = (-111.0, -8.0), (114.0, 16.0)
        elevated = shapely.LineString([start, (-27, -8), (18, 6), (45, 6), finish])
        tram = shapely.LineString([(0, -42), (0, 42)])
        lower_road = shapely.LineString([(-16, -50), (-16, 50)])
        road = {"class": "secondary", "oneway": 1}
        rail = {"class": "transit", "subclass": "tram"}
        lower = (
            (shapely.LineString([west, start]), road),
            (shapely.LineString([finish, east]), road),
            (tram, rail),
            (lower_road, {"class": "service"}),
        )

        def ground(xy):
            return np.asarray(xy) @ [0.01, 0.005]

        source = SimpleNamespace(
            features=[
                ("transportation", elevated, road | {"brunnel": "bridge", "layer": 1}),
                *(("transportation", line, tags) for line, tags in lower),
            ],
            height=ground,
            road_bridge_context=(
                {
                    (1, start): BridgeApproach(np.array([start, west]), True, False),
                    (1, finish): BridgeApproach(np.array([finish, east]), False, True),
                },
                lower,
            ),
            street_tram_lines=(tram,),
        )
        meshes = assemble(source, 115.0)
        [deck] = meshes.architecture.road_bridges
        self.assertAlmostEqual(deck.width, 3.25)
        centre = deck.sections.mean(axis=1)
        anchors = centre[[0, -1]]
        np.testing.assert_allclose(deck.height(anchors), ground(anchors), atol=1e-6)
        self.assertTrue(all(np.linalg.norm(anchors - (start, finish), axis=1) > 1))
        slope = np.diff(deck.height(centre)) / np.diff(deck.station)
        self.assertLessEqual(np.max(abs(slope)), 0.12 + 1e-6)

        crossing = elevated.intersection(tram)
        xy = shapely.get_coordinates(crossing)
        road_surface = indexed_surface_elevations(meshes["road"])
        self.assertAlmostEqual(road_surface(xy)[0], deck.height(xy)[0])
        lower_xy = shapely.get_coordinates(elevated.intersection(lower_road))
        lower_surface = indexed_surface_elevations(meshes.ground_pavement("road"))
        np.testing.assert_allclose(lower_surface(lower_xy), ground(lower_xy), atol=1e-6)
        self.assertGreater(road_surface(lower_xy)[0] - lower_surface(lower_xy)[0], 4.8)
        verification = np.stack(
            np.meshgrid(
                np.array([-0.5, 0.5]) * RAIL_HEAD_SPACING_M, np.linspace(-7, 7, 81)
            ),
            axis=-1,
        ).reshape(-1, 2)
        rail_z = indexed_surface_elevations(meshes["rail head"])(verification)
        self.assertTrue(np.isfinite(rail_z).all())
        top_z = deck.height(verification)
        under = np.isfinite(top_z)
        self.assertTrue(under.any())
        clearance = top_z[under] - SLAB_DEPTH - rail_z[under]
        self.assertGreaterEqual(clearance.min(), LOWER_CLEARANCE["transit"])
        vertices = deck.top.vertices
        self.assertGreaterEqual((vertices[:, 2] - ground(vertices[:, :2])).min(), -1e-6)
        self.assertIn("bridge deck", meshes)
