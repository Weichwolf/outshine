import unittest
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.platform_canopies import (
    PlatformCanopy,
    draw_side_platform_shelters,
    fit_platform_annexes,
    platform_canopies,
)
from outshine.architecture.buildings.rail_station import StationHall
from outshine.architecture.transport.bridge_junctions import BridgeJunction, patch_mesh
from outshine.architecture.transport.bridges import WaterCrossing
from outshine.architecture.transport.covered_footways import (
    _crossing_leads,
    covered_spans,
    crossing_courses,
)
from outshine.architecture.transport.crossing_corridor import (
    crossing_link_courses,
    divided_crossing_courses,
    observed_crossing_approaches,
)
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.deck_grades import section_deck_edge
from outshine.architecture.transport.elevated_rail import (
    DECK_CLEARANCE_MARGIN,
    VEHICLE_CLEARANCE,
    ElevatedRailDeck,
    canonical_rail_deck_features,
    deck_footprint,
    draw_elevated_rail,
    plan_elevated_rail,
    rail_guard_openings,
)
from outshine.architecture.transport.elevated_rail_forks import (
    _rail_head_sampler,
    connect_elevated_rail_forks,
    preserves_ground_rail_routes,
)
from outshine.architecture.transport.paved_rail_approaches import (
    _clears_overhead_decks,
    _pavement_masks,
    _plaza_exit_seat,
    _plaza_outlet,
    _plaza_span,
    _seated_sections,
    _transverse_contacts,
)
from outshine.architecture.transport.paved_rail_profile import fit_paved_rail_profile
from outshine.architecture.transport.rail_approaches import _light_rail_curve
from outshine.architecture.transport.rail_ballast import RailBallastAnchor
from outshine.architecture.transport.rail_bank_contacts import join_bank_rail
from outshine.architecture.transport.rail_bridge_forks import (
    DeckRailFork,
    retune_fork_to_ground_routes,
)
from outshine.architecture.transport.rail_deck_curves import deck_curve
from outshine.architecture.transport.rail_deck_profiles import fit_rail_deck_profile
from outshine.architecture.transport.rail_deck_routes import deck_turnout_courses
from outshine.architecture.transport.rail_deck_supports import (
    FRAME_SPAN_M,
    support_footprints,
)
from outshine.architecture.transport.rail_deck_turnouts import DeckRailTurnout
from outshine.architecture.transport.rail_design import RailDesign, default_rail_design
from outshine.architecture.transport.rail_diamond_geometry import ballast_area
from outshine.architecture.transport.rail_fork_handoffs import (
    RailForkHandoff,
    fit_rail_fork_handoff,
)
from outshine.architecture.transport.rail_formation import RailFormation
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailRecipe,
    build_rail_hardware,
    rail_foot_reach,
)
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.rail_turnouts import (
    MINIMUM_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
    RailDiamond,
    TrackLayout,
    Turnout,
    track_layout,
)
from outshine.architecture.transport.rail_vehicle import CAR_MARGIN_M, car_footprints
from outshine.architecture.transport.route_graph import RouteNode, route_graph
from outshine.architecture.transport.route_portals import (
    RoutePortal,
    RouteRailBridgeFork,
)
from outshine.architecture.transport.route_tiles import geography
from outshine.architecture.transport.shared_rail import (
    _track_patch_group,
    fit_rail_bed,
)
from outshine.architecture.transport.surface_rail import (
    plan_surface_rail,
    surface_rail_axes,
    surface_rail_blockers,
)
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.architecture.transport.water_crossing_sites import fit_water_crossing_site
from outshine.architecture.transport.water_span import WaterSpan
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.terrain.lattice import terrain_grid, terrain_height
from outshine.water.water_surface import WaterBody
from outshine.world.covered_footways import _same_crossing
from outshine.world.mesh import assemble
from outshine.world.rail_approach_context import (
    _plaza_connections,
    plan_contextual_water_decks,
)
from outshine.world.rail_deck_context import rail_deck_profiles
from outshine.world.view import support_height
from shapely.affinity import rotate

from lib.tests.fixtures.infrastructure.rail_vehicle import check_rail_heads
from lib.tests.reference.test_route_graph import EAST, WEST, layer, way


class ElevatedRailTest(unittest.TestCase):
    def test_short_first_chord_preserves_both_heads_on_a_skew_cut(self):
        angle = np.deg2rad(2)
        tangent = np.array([np.cos(angle), np.sin(angle)])
        axis = shapely.LineString([(0, 0), 0.023 * tangent, 31 * tangent])
        for line in (axis, axis.reverse()):
            [(bed, products)] = plan_surface_rail(
                (),
                shapely.box(-50, -50, 50, 50),
                lambda xy: np.zeros(len(xy)),
                blocked=(),
                routes=(line,),
            )
            np.testing.assert_allclose(
                bed.centreline[[0, -1]], np.asarray(line.coords)[[0, -1]]
            )
            sample = indexed_surface_elevations(
                next((v, f) for material, v, f in products if material == "rail head")
            )
            offset = tangent[::-1] * [-1, 1] * RAIL_HEAD_SPACING_M / 2
            for side in (-1, 1):
                points = (
                    np.array([0.001, 0.023, 30.999])[:, None] * tangent + side * offset
                )
                self.assertTrue(np.isfinite(sample(points)).all())

    def test_profile_break_at_track_joint_keeps_one_vertex_in_both_directions(self):
        profile = SimpleNamespace(
            origin=np.zeros(2),
            direction=np.array([1.0, 0.0]),
            deck_breaks=lambda: np.array([2.0, np.nextafter(4.0, 5.0)]),
        )
        track = np.array([[0.0, 0.0], [4.0, 0.0], [6.0, 0.0]])
        for line in (track, track[::-1]):
            result = section_deck_edge(line, profile)
            np.testing.assert_array_equal(np.abs(np.diff(result[:, 0])), [2, 2, 2])

    def test_approach_keeps_bridge_grade_when_span_is_outside_view(self):
        rail = {"class": "rail", "subclass": "rail"}
        bridge = way(1, [(10, 60), (45, 60)], rail | {"brunnel": "bridge", "layer": 1})
        approach = way(2, [(45, 60), (110, 60)], rail)
        separate = way(3, [(45, 68), (110, 68)], rail)
        graph = route_graph({WEST: layer(bridge, approach, separate, extent=128)})
        longitude, latitude = geography(graph.paths[0].nodes[-1].point)

        def project(lon, lat):
            return 10_000 * np.c_[lon - longitude, lat - latitude]

        def flat(xy):
            return np.zeros(len(xy))

        def local(xy):
            self.assertTrue((xy[:, 0] >= 10).all())
            return flat(xy)

        crossing = shapely.LineString([(-25, -15), (-25, 15)])
        source = SimpleNamespace(
            rail_context_graph=graph,
            viaduct_context=(("transportation", crossing, {"class": "secondary"}),),
            covered_height=flat,
            metric=project,
            road_terrain=SimpleNamespace(
                grid=lambda _: terrain_grid(SimpleNamespace(height=flat), 70)
            ),
        )
        profiles = rail_deck_profiles(source)
        grade = profiles.approach_grade(shapely.box(10, -20, 70, 20), local)
        self.assertGreater(grade(np.array([[15, 0]]))[0], 2.0)
        other_y = project(*geography(graph.paths[2].nodes[0].point))[0, 1]
        self.assertGreater(abs(other_y), 4.0)
        self.assertEqual(grade(np.array([[15, other_y]]))[0], 0.0)

    def test_walk_below_rail_deck_gets_a_checked_crossfall_and_fixed_outside_grade(
        self,
    ):
        rail = shapely.LineString([(-28, 0), (28, 0)])
        walk = shapely.LineString([(0, -16), (0, 16)])
        source = SimpleNamespace(
            height=lambda xy: 0.14 * xy[:, 0] + 0.03 * xy[:, 1],
            features=[
                (
                    "transportation",
                    rail,
                    {"class": "rail", "brunnel": "bridge", "id": 1},
                ),
                (
                    "transportation",
                    walk,
                    {"class": "path", "subclass": "footway", "id": 2},
                ),
            ],
        )
        world = assemble(source, 36)
        (passage,) = world.architecture.covered_footways
        self.assertEqual(passage.source, 2)
        self.assertGreaterEqual(passage.minimum_clearance_m, 2.7)
        route = world.paved_walk_route(
            *shapely.get_coordinates(passage.course)[[0, -1]],
            passage.footprint,
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)
        self.assertGreater(route.length, 16.0)
        self.assertTrue(
            passage.course.buffer(1e-6).covers(shapely.LineString([(0, -8), (0, 8)]))
        )
        heights = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        offsite = np.array([[0.4, -13.0], [-0.4, 13.0]])
        self.assertFalse(passage.footprint.intersects(shapely.MultiPoint(offsite)))
        np.testing.assert_allclose(heights(offsite), source.height(offsite), atol=1e-6)

    def test_deck_beside_a_walk_does_not_contribute_an_empty_span(self):
        axis = shapely.LineString([(0, -16), (0, 16)])
        beside = SimpleNamespace(footprint=shapely.box(0.2, -4, 5, 4))
        across = SimpleNamespace(footprint=shapely.box(-5, 6, 5, 10))
        spans = tuple(covered_spans(axis, (beside, across), 1.8))
        self.assertEqual(spans, (shapely.LineString([(0, 6), (0, 10)]),))

    def _three_deck_source(self, walk):
        return SimpleNamespace(
            height=lambda xy: 0.14 * xy[:, 0] + 0.03 * xy[:, 1],
            features=[
                *(
                    (
                        "transportation",
                        shapely.LineString([(-32, y), (32, y)]),
                        {"class": "rail", "brunnel": "bridge", "id": i},
                    )
                    for i, y in enumerate((-15, 0, 15), 1)
                ),
                (
                    "transportation",
                    walk,
                    {"class": "path", "subclass": "footway", "id": 4},
                ),
            ],
        )

    def test_walk_joins_three_decks_and_open_gaps_on_one_swept_profile(self):
        source = self._three_deck_source(shapely.LineString([(0, -32), (0, 32)]))
        world = assemble(source, 38)
        (passage,) = world.architecture.covered_footways
        self.assertEqual(passage.source, 4)
        self.assertGreaterEqual(passage.minimum_clearance_m, 2.7)
        route = world.paved_walk_route(
            (0, -23),
            (0, 23),
            shapely.box(-1, -24, 1, 24),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)
        self.assertAlmostEqual(route.length, 46)

    def test_long_approach_grades_up_to_the_reserved_road_landing(self):
        source = self._three_deck_source(shapely.LineString([(0, 60), (0, -60)]))
        source.features.append(
            (
                "transportation",
                shapely.LineString([(-28, -45), (28, -45)]),
                {"class": "minor", "id": 6},
            )
        )
        world = assemble(source, 65)
        (passage,) = world.architecture.covered_footways
        (crossing,) = world.architecture.ground_crosswalks
        self.assertEqual(crossing.source, passage.source)
        self.assertTrue(passage.footprint.disjoint(crossing.footprint))
        self.assertGreaterEqual(passage.minimum_clearance_m, 2.7)
        route = world.paved_walk_route(
            (0, -37),
            (0, 22),
            shapely.box(-2, -40, 2, 24),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
            maximum_traces=32,
        )
        self.assertIsNotNone(route)
        self.assertAlmostEqual(route.length, 59)

    def test_deck_walk_continues_over_unmarked_busway_in_both_directions(self):
        for ends in ([(0, -60), (0, 60)], [(0, 60), (0, -60)]):
            with self.subTest(ends=ends):
                source = self._three_deck_source(shapely.LineString(ends))
                source.height = lambda xy: 0.04 * xy[:, 0] + 0.02 * xy[:, 1]
                source.features.append(
                    (
                        "transportation",
                        shapely.LineString([(-28, -45), (28, -45)]),
                        {"class": "busway", "id": 6},
                    )
                )
                world = assemble(source, 65)
                (passage,) = world.architecture.covered_footways
                (crossing,) = world.architecture.ground_crosswalks
                self.assertFalse(crossing.marked)
                self.assertIsNotNone(crossing.connected_course)
                self.assertGreaterEqual(passage.minimum_clearance_m, 2.7)
                self.assertTrue(passage.footprint.covers(crossing.footprint))
                self.assertLessEqual(crossing.centreline_grade, 0.08)
                route = world.paved_walk_route(
                    (0, -53),
                    (0, 22),
                    shapely.box(-2, -55, 2, 24),
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_traces=8,
                )
                self.assertIsNotNone(route)
                self.assertAlmostEqual(route.length, 75)

    def test_short_busway_landing_keeps_both_turns_and_transverse_walk(self):
        source = self._three_deck_source(shapely.LineString([(0, -55), (0, 60)]))
        source.height = lambda xy: 0.04 * xy[:, 0] + 0.02 * xy[:, 1]
        source.features.extend(
            [
                (
                    "transportation",
                    shapely.LineString([(-28, -45), (28, -45)]),
                    {"class": "busway", "id": 6},
                ),
                (
                    "transportation",
                    shapely.LineString([(20, -55), (-20, -55)]),
                    {"class": "path", "subclass": "footway", "id": 7},
                ),
            ]
        )
        world = assemble(source, 65)
        (passage,) = world.architecture.covered_footways
        self.assertEqual(len(passage.connections), 2)
        self.assertGreaterEqual(passage.minimum_clearance_m, 2.7)
        for start, end, length in [
            ((-6, -55), (0, 22), 83),
            ((6, -55), (0, 22), 83),
            ((-6, -55), (6, -55), 12),
        ]:
            with self.subTest(start=start, end=end):
                trace = world.paved_walk_route(
                    start,
                    end,
                    shapely.box(-8, -58, 8, 24),
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_traces=8,
                )
                self.assertIsNotNone(trace)
                self.assertAlmostEqual(trace.length, length, places=4)
        source.features[-1][2]["access"] = "private"
        private = assemble(source, 65)
        self.assertFalse(
            any(item.connections for item in private.architecture.covered_footways)
        )

    def test_divided_crossing_stops_at_first_junction_in_either_direction(self):
        line = shapely.LineString
        axis = line([(-4, 0), (32, 0)])
        tags = {"id": 8, "class": "path", "subclass": "footway"}

        def contact(road, start, **overrides):
            values = {
                "road": road,
                "source": 8,
                "course": line([(start, 0), (start + 6, 0)]),
                "marked": True,
                "requires_grade_fit": False,
                "connected_course": None,
            }
            return SimpleNamespace(**(values | overrides))

        first = contact(1, 3)
        second = contact(2, 13)
        ends = shapely.STRtree([line([(x, -2), (x, 2)]) for x in [24, 21, 0]])

        def paths(start=0, other=second, props=tags, receivers=ends):
            return list(
                divided_crossing_courses(
                    shapely.Point(start, 0),
                    [second if start else first, other],
                    [(axis, props)],
                    receivers,
                )
            )

        for origin, target, other in [(0, 21, second), (21, 0, first)]:
            [(i, j, path)] = paths(origin, other)
            self.assertEqual((i, j), (0, 1))
            self.assertEqual(list(path.coords), [(origin, 0), (target, 0)])
        self.assertFalse(paths(props=tags | {"access": "private"}))
        self.assertFalse(paths(receivers=shapely.STRtree([])))
        for other in (
            contact(1, 13),
            contact(2, 16),
            contact(2, 13, source=7),
            contact(2, 13, marked=False),
            contact(2, 13, connected_course=axis),
            contact(2, 13, requires_grade_fit=True),
        ):
            self.assertFalse(paths(other=other))

    def test_crossing_link_follows_public_arm_to_nearest_receiver(self):
        line = shapely.LineString
        crossing = SimpleNamespace(source=4, course=line([(10, 0), (15, 0)]))
        axis = line([(-20, 0), (30, 0)])
        tags = {"class": "path", "subclass": "footway", "id": 4}
        arm = line([(-6, 0), (0, 0), (6, 0)])
        turns = tuple(line([(0, 20), (0, 0), end]) for end in [(-6, 0), (6, 0)])
        near, far, distant = (line([(x, -10), (x, 10)]) for x in (22, 26, 29))

        def links(route, props, transverse, destinations):
            return crossing_link_courses(
                turns, transverse, crossing, [(route, props)], destinations
            )

        for route, transverse in ((axis, arm), (axis.reverse(), arm.reverse())):
            paths = links(route, tags, transverse, [far, near])
            self.assertEqual([path.length for path in paths], [42, 28])
            self.assertTrue(all(path.coords[-1] == (22, 0) for path in paths))
        self.assertFalse(links(axis, tags, arm, [distant]))
        self.assertFalse(links(axis, tags | {"access": "private"}, arm, [near]))
        self.assertFalse(links(line([(8, 0), (30, 0)]), tags, arm, [near]))

    def test_landing_uses_mapped_node_and_preserves_fitted_cross_slope(self):
        line = shapely.LineString
        crossing = SimpleNamespace(source=4, course=line([(10, 0), (15, 0)]), width=2)
        axis = line([(-20, 0), (30, 0)])
        tags = {"class": "path", "subclass": "footway", "id": 4}
        receiver = SimpleNamespace(
            alignment=line([(23, -40), (23, 40)]),
            course=line([(23.0001, -40), (23.0001, 40)]),
        )
        for route in (axis, axis.reverse()):
            first, last = observed_crossing_approaches(
                crossing, [(route, tags)], receiver=receiver
            )
            self.assertIsNone(first.receiver)
            self.assertEqual(
                last.course.interpolate(-last.width / 2).coords[0], (23, 0)
            )
            self.assertLess(last.receiver.length, receiver.course.length)
            self.assertTrue(receiver.course.covers(last.receiver))
            self.assertTrue(last.receiver.covers(shapely.Point(23.0001, 0)))
        for x in (12, 29.5, 31):
            receiver.alignment = line([(x, -1), (x, 1)])
            self.assertFalse(
                observed_crossing_approaches(
                    crossing, [(axis, tags)], receiver=receiver
                )
            )

    def test_crossing_alias_requires_same_road_course_and_footprint(self):
        course = shapely.LineString([(10, 0), (15, 0)])

        def record(road, line, width):
            return SimpleNamespace(
                road=road, course=line, footprint=line.buffer(width / 2)
            )

        item = record(7, course, 2)
        records = [
            item,
            record(7, course.reverse(), 2),
            record(9, course, 2),
            record(7, course, 3),
        ]
        self.assertEqual(_same_crossing(records, item), [0, 1])

    def test_crossing_turns_reject_ambiguous_arms_and_merge_seam_copies(self):
        axis = shapely.LineString([(0, 0), (0, 100)])
        span = shapely.LineString([(0, 35), (0, 55)])
        crossing = SimpleNamespace(
            course=shapely.LineString([(0, 4), (0, 10)]),
            connected_course=None,
            requires_grade_fit=False,
        )
        line = shapely.LineString([(-20, 0), (20, 0)])

        def candidates(*lines):
            return list(
                crossing_courses(axis, span, 2, [crossing], receivers=lambda *_: lines)
            )

        self.assertEqual(len(candidates(line, line.reverse())), 1)
        self.assertEqual(candidates(line, shapely.LineString([(0, 0), (12, -12)])), [])

    def test_crossing_course_keeps_existing_links_and_requires_a_far_landing(self):
        axis = shapely.LineString([(0, 0), (0, 100)])
        span = shapely.LineString([(0, 30), (0, 60)])

        def crossing(y, linked=None):
            return SimpleNamespace(
                course=shapely.LineString([(0, y), (0, y + 5)]),
                connected_course=linked,
                requires_grade_fit=False,
            )

        rejected = [crossing(5), crossing(14, axis), crossing(90)]
        self.assertEqual(list(crossing_courses(axis, span, 2, rejected)), [])

    def test_crossing_leads_ignore_other_axes_and_respect_joint_reach(self):
        axis = shapely.LineString([(0, 0), (0, 160)])
        crossings = [
            SimpleNamespace(course=shapely.LineString([(x, y), (x, y + 6)]), width=2.0)
            for x, y in [(0, 10), (0, 140), (1, 40)]
        ]
        leads = list(_crossing_leads(axis, 60, 100, 2, crossings))
        self.assertEqual([(lo, hi) for _, lo, hi in leads], [(19, 100), (60, 137)])

    def test_fitted_rail_deck_owns_its_outline_above_a_ground_footway(self):
        track = shapely.LineString([(-32, 0), (32, 0)])
        walk = shapely.LineString([(0, -15), (0, 15)])
        outline = shapely.MultiPolygon(
            [
                shapely.box(-32, -7, 32, 7),
                shapely.box(34, 8, 39, 12),
            ]
        )
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", track, bridge | {"class": "rail", "id": 1}),
                ("transportation", outline, bridge | {"class": "bridge", "id": 2}),
                (
                    "transportation",
                    walk,
                    {"class": "path", "subclass": "footway", "id": 3},
                ),
            ],
        )
        world = assemble(source, 44)
        road = indexed_surface_elevations(world["road"])
        np.testing.assert_allclose(road([[36.0, 10.0]]), 0.035)
        self.assertTrue(np.isneginf(road([[0.0, -5.0], [0.0, 5.0]])).all())
        sidewalk = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        np.testing.assert_allclose(sidewalk([[0.0, -5.0], [0.0, 0.0], [0.0, 5.0]]), 0.0)
        deck = indexed_surface_elevations(world["bridge deck"])
        self.assertGreater(deck([[0.0, 0.0]])[0], 2.5)

    def test_buffered_tiles_keep_both_mapped_bridge_mouths(self):
        bridge = {"class": "rail", "layer": 1, "brunnel": "bridge", "gauge": "1435"}
        west, east = [], []
        for identifier, row in ((71, 56), (72, 59)):
            west.append(way(identifier, [(4, row), (100, row), (150, row)], bridge))
            east.append(way(identifier, [(-8, row), (22, row), (105, row)], bridge))
        graph = route_graph(
            {WEST: layer(*west, extent=128), EAST: layer(*east, extent=128)}
        )
        longitude, latitude = geography(graph.paths[0].nodes[-1].point)

        def project(lon, lat):
            return 10_000 * np.c_[lon - longitude, lat - latitude]

        raw = [
            ("transportation", shapely.LineString([(-200, 0), (12, 0)]), bridge),
            ("transportation", shapely.LineString([(-7, 0), (180, 0)]), bridge),
        ]
        features = tuple(canonical_rail_deck_features(raw, graph, project))
        height = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=height), 225)
        [deck] = plan_elevated_rail(
            features,
            shapely.box(-225, -30, 225, 30),
            shapely.Polygon(),
            (),
            shapely.Polygon(),
            vertices,
            quads,
            height,
            ground_routes={"road": shapely.box(-3, -20, 3, 20)},
        )
        expected = {
            tuple(project(*geography(path.nodes[0].point))[0])
            for path in graph.paths
            if path.source[0] == WEST
        }
        self.assertEqual(len(deck.tracks), 2)
        self.assertEqual({min(track.coords) for track in deck.tracks}, expected)
        self.assertTrue(all(recipe.gauge_m == 1.435 for recipe in deck.track_recipes))

    def test_profile_keeps_bridge_rail_and_road_clearance_across_crops(self):
        axis = shapely.LineString([(-90, 0), (90, 0)])
        roads = [shapely.LineString([(x, -28), (x, 28)]) for x in (-40, 40)]
        pavement = shapely.union_all([route_area(road, 7) for road in roads])
        footprint = deck_footprint((axis,))
        depth = SLAB_DEPTH + DECK_CLEARANCE_MARGIN
        height = lambda xy: 0.018 * xy[:, 0]
        profile = fit_rail_deck_profile(
            (axis,),
            footprint,
            [
                (footprint, depth),
                (footprint.intersection(pavement), depth + VEHICLE_CLEARANCE),
            ],
            lambda shape: float(np.max(height(shapely.get_coordinates(shape)))),
        )
        features = [("transportation", axis, {"class": "rail", "brunnel": "bridge"})]
        vertices, quads = terrain_grid(SimpleNamespace(height=height), 100)
        xs = np.linspace(-52.25, 52.25, 419)
        centre = np.c_[xs, np.zeros_like(xs)]
        south_head = np.c_[xs, np.full_like(xs, -RAIL_HEAD_SPACING_M / 2)]
        surfaces = []
        for west, east in ((-95, 55), (-55, 95)):
            extent = shapely.box(west, -50, east, 50)
            [deck] = plan_elevated_rail(
                features,
                extent,
                shapely.Polygon(),
                (BuildingVolume(shapely.box(4, 1, 6, 2), 0.0, 1.0),),
                shapely.Polygon(),
                vertices,
                quads,
                height,
                ground_routes={"road": pavement.intersection(extent)},
                profile_for=lambda *_: profile,
            )
            self.assertIs(deck.profile, profile)
            meshes = MeshBuffers()
            draw_elevated_rail(meshes, deck, height, {}, {})
            soffit = indexed_surface_elevations(meshes["bridge deck"])(
                centre, ceiling=deck.height(centre) - SLAB_DEPTH / 2
            )
            head = indexed_surface_elevations(meshes["rail head"])(south_head)
            self.assertTrue(np.isfinite(head).all())
            self.assertGreaterEqual(
                (soffit - height(centre))[
                    shapely.intersects_xy(pavement, *centre.T)
                ].min(),
                VEHICLE_CLEARANCE,
            )
            self.assertGreater(np.ptp(head), 0.5)
            surfaces.append(head)
        np.testing.assert_allclose(*surfaces, atol=1e-7, rtol=0)

    def test_rail_clearance_uses_solid_areas_from_mixed_footprint_overlays(self):
        solid = shapely.box(0, 0, 5, 5)
        rim = shapely.LineString([(8, 0), (8, 5)])
        combined = shapely.GeometryCollection([solid, rim])
        self.assertTrue(surface_rail_blockers((combined,), ()).equals(solid))

    def test_plaza_track_uses_fitted_clearance_at_a_crossing_deck(self):
        footprint = shapely.box(-20, -1.65, 20, 1.65)
        bed = Mesh(
            np.array(
                [[-20, -1.65, 0.2], [20, -1.65, 0.2], [20, 1.65, 0.2], [-20, 1.65, 0.2]]
            ),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        deck = SimpleNamespace(
            footprint=shapely.box(-4, -12, 4, 12),
            soffit=lambda xy: 5.0 + 0.02 * xy[:, 0],
        )
        self.assertTrue(_clears_overhead_decks(bed, footprint, (deck,)))
        deck.soffit = lambda xy: 5.0 + 0.06 * xy[:, 0]
        self.assertFalse(_clears_overhead_decks(bed, footprint, (deck,)))

    def test_plaza_context_keeps_a_source_bridge_beyond_the_view(self):
        anchor = shapely.LineString([(-90, 0), (-30, 0)])
        guide = shapely.LineString([(-30, 0), (120, 0)])
        unrelated = shapely.LineString([(-90, 1), (-30, 1)])
        rail = {"class": "transit", "subclass": "light_rail"}
        bridge = {**rail, "brunnel": "bridge", "layer": 1}
        features = [
            ("transportation", anchor, bridge),
            ("transportation", unrelated, bridge),
            ("transportation", guide, rail),
        ]
        plaza = shapely.box(5, -3, 65, 3)
        extent = shapely.box(-10, -20, 60, 20)
        [(deck, lead)] = tuple(_plaza_connections(features, (), plaza, extent))
        self.assertEqual(deck, shapely.normalize(anchor))
        self.assertEqual(lead.coords[-1], (87, 0))

    def test_plaza_context_reaches_the_next_crossing_outside_the_plaza(self):
        anchor = shapely.LineString([(-90, 0), (-30, 0)])
        guide = shapely.LineString([(-30, 0), (400, 0)])
        light_rail = {"class": "transit", "subclass": "light_rail"}
        features = [
            ("transportation", anchor, light_rail | {"brunnel": "bridge"}),
            ("transportation", guide, light_rail),
        ]
        path = shapely.LineString([(270, -14), (270, 14)])
        paved = [(path, {"class": "path", "subclass": "footway"})]
        plaza = shapely.box(5, -3, 65, 3)
        extent = shapely.box(250, -20, 290, 20)
        [(deck, lead)] = _plaza_connections(features, paved, plaza, extent)
        self.assertEqual(deck, shapely.normalize(anchor))
        self.assertTrue(lead.crosses(path))
        self.assertEqual(lead.coords[-1], (350, 0))

    def test_plaza_exit_seat_leaves_enough_tangent_to_fit_the_next_curve(self):
        guide = shapely.LineString([(-40, 0), (40, 0), (80, 8), (340, 8)])
        path = shapely.LineString([(220, -14), (220, 28)])
        paved = [(path, {"class": "path", "subclass": "footway"})]
        stop = 79.3
        seat = _plaza_exit_seat(guide, paved, 58, stop)
        self.assertLess(seat, stop)
        self.assertGreater(seat, 58 + 2 * BALLAST_WIDTH)
        self.assertAlmostEqual(guide.interpolate(seat).y, 0)

    def test_plaza_exit_fits_nearby_crossings_and_reserves_the_next_contact(self):
        guide = shapely.LineString([(0, 0), (200, 0)])
        path = {"class": "path", "subclass": "footway"}
        paved = [
            (shapely.LineString([(crossing, -5), (crossing, 5)]), path)
            for crossing in (106, 114, 127, 147)
        ]
        self.assertEqual(_plaza_outlet(guide, paved, 100), (127, 137))

    def test_pedestrian_plaza_continuation_joins_touching_ground_areas(self):
        guide = shapely.LineString([(0, 0), (420, 0)])
        plaza = {"class": "path", "subclass": "pedestrian"}
        paved = [
            (shapely.box(5, -8, 36, 8), {**plaza, "brunnel": "bridge"}),
            (shapely.box(20, -8, 100, 8), plaza),
            (shapely.box(100, -8, 340, 8), plaza),
            (shapely.box(350, -8, 400, 8), plaza),
        ]
        span, area = _plaza_span(guide, paved, 0)
        np.testing.assert_allclose(span, (20, 340))
        self.assertTrue(area.covers(shapely.Point(100, 0)))
        self.assertFalse(area.covers(shapely.Point(345, 0)))

    def test_rail_continuation_seats_on_the_previous_cap_before_a_near_turn(self):
        course = _light_rail_curve(
            shapely.LineString([(0, 0), (1.9, 0), (22, 1.6), (80, 2)]),
            BALLAST_WIDTH,
        )
        edge = np.array([[0, -BALLAST_WIDTH / 2], [0, BALLAST_WIDTH / 2]])
        layout = _seated_sections(course, edge, RailRecipe())
        self.assertIsNotNone(layout)
        np.testing.assert_allclose(layout[1][0], edge, atol=4e-6)
        self.assertTrue(layout[3].is_valid)

    def test_paved_rail_continuation_selects_at_grade_through_crossings(self):
        guide = shapely.LineString([(0, 0), (100, 0)])
        path = {"class": "path", "subclass": "footway"}
        street = {"class": "tertiary"}
        ways = [
            ([(15, -8), (15, 8)], path),
            ([(25, -8), (25, 8)], path),
            ([(37, -8), (53, 8)], street),
            ([(55, -8), (55, 8)], {**street, "brunnel": "bridge"}),
            ([(60, -8), (60, 8)], {**street, "layer": -1}),
            ([(65, -8), (65, 8)], {**path, "subclass": "steps"}),
            ([(70, 0), (70, 8)], path),
            ([(71, 0), (75, 0)], street),
            ([(80, -0.8), (90, 0.8)], street),
            ([(93, -8), (93, 8)], {**street, "access": "no"}),
            ([(98, -8), (98, 8)], path),
        ]
        paved = [(shapely.LineString(xy), tags) for xy, tags in ways]
        np.testing.assert_allclose(_transverse_contacts(guide, paved, 20, 95), [25, 45])

    def test_only_the_coincident_part_of_a_service_way_belongs_to_the_track(self):
        guide = shapely.LineString([(0, 0), (50, 0)])
        service = shapely.LineString([(5, 0), (23, 0), (33, 7), (40, 7)])
        street = shapely.LineString([(35, -8), (35, 3)])
        road, _, aliases, public = _pavement_masks(
            [
                (service, {"class": "service", "access": "no"}),
                (street, {"class": "minor"}),
            ],
            guide,
            shapely.box(-10, -15, 60, 15),
        )
        self.assertTrue(aliases.covers(shapely.Point(12, 0)))
        self.assertFalse(road.covers(shapely.Point(12, 0)))
        self.assertTrue(road.covers(shapely.Point(36, 7)))
        self.assertFalse(public.covers(shapely.Point(36, 7)))
        self.assertTrue(public.covers(shapely.Point(35, 0)))

    def test_deck_approach_and_public_crossing_share_a_fitted_height(self):
        station = np.arange(0.0, 62.0, 2)
        sections = np.stack(
            (
                np.c_[station, np.full(len(station), -1.65)],
                np.c_[station, np.full(len(station), 1.65)],
            ),
            axis=1,
        )
        area = shapely.box(16, -14, 44, 14)
        road = shapely.box(28, -14, 32, 14)
        zone = shapely.box(28, -0.85, 32, 0.85)
        patch = patch_mesh(
            area,
            lambda xy: np.zeros(len(xy)),
            np.zeros(2),
            1,
            breaks=(road.boundary, zone.boundary),
        )
        result = fit_paved_rail_profile(
            station,
            sections,
            np.linspace(1.1, 0.53, len(station)),
            (1.1, 1.1, 0.53, 0.53),
            np.full(len(station), -np.inf),
            patch,
            area,
            zone,
            road,
            shapely.Polygon(),
        )
        self.assertIsNotNone(result)
        heads, fitted = result
        sample = indexed_surface_elevations((fitted.vertices, fitted.triangles))
        np.testing.assert_allclose(
            sample([[30, -0.75], [30, 0.75]]), heads[15] - 0.007, atol=2e-6
        )
        np.testing.assert_allclose(sample([[30, -14], [30, 14]]), 0, atol=2e-6)

    def test_ballast_heights_batch_a_long_earthwork(self):
        deck = Mesh([(0, 0, 1), (8, 0, 1.08), (0, 8, 1)], [(0, 1, 2)])
        axis = np.array([(0, 0), (8, 0)])
        formation = RailFormation(
            shapely.Polygon(deck.vertices[:, :2]), axis, SurfaceSampler(deck)
        )
        x = np.linspace(0.1, 6, 11)
        ground = np.c_[x, np.ones(len(x)), np.zeros(len(x))]
        with (
            patch(
                "outshine.architecture.transport.rail_formation.SURFACE_QUERY_LIMIT", 3
            ),
            patch.object(
                SurfaceSampler,
                "partition_heights",
                wraps=formation.surface.partition_heights,
            ) as sample,
        ):
            np.testing.assert_allclose(formation.heights(ground), 1 + 0.01 * x)
        self.assertEqual(
            [len(call.args[0]) for call in sample.call_args_list], [3, 3, 3, 2]
        )

    def test_parallel_tracks_share_ballast_without_losing_sleepers(self):
        extent = shapely.box(-35, -10, 35, 10)
        tracks = (
            shapely.LineString([(-25, 0), (25, 0)]),
            shapely.LineString([(-20, 2.9), (20, 2.9)]),
        )

        def height(xy):
            return 0.01 * xy[:, 0]

        [(formation, products)] = plan_surface_rail(
            (), extent, height, blocked=(), routes=tracks
        )
        self.assertEqual(formation.running_axes, tracks)
        sample = _rail_head_sampler(((formation, products),))
        stations = np.linspace(-19.9, 19.9, 401)
        for ordinate in (0, 2.9):
            for offset in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
                sites = np.c_[stations, np.full_like(stations, ordinate + offset)]
                np.testing.assert_allclose(
                    sample(sites),
                    height(sites) + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                    atol=1e-6,
                )
        sleepers = next(
            pts for material, pts, _ in products if material == "rail sleeper"
        )
        self.assertTrue(np.any(sleepers[:, 1] < -1.29))
        self.assertTrue(np.any(sleepers[:, 1] > 4.19))

    def test_surface_track_rounds_a_kink_that_crowds_the_adjacent_ballast(self):
        through = shapely.LineString([(-42, 0), (50, 0)])
        branch = shapely.LineString(
            [(-42, 0), (-12, -4), (0, -3.17), (15, -4.4), (42, -4.4)]
        )
        extent = shapely.box(-60, -12, 60, 7)
        branch_source = branch.buffer(1e-5)
        design = RailDesign(RailRecipe(gauge_m=1.52))

        def design_for(axis):
            if branch_source.covers(axis):
                return design
            return default_rail_design(axis) if through.covers(axis) else None

        def fit(blocked=()):
            return plan_surface_rail(
                (),
                extent,
                lambda xy: np.zeros(len(xy)),
                blocked=blocked,
                routes=(through, branch),
                design_for=design_for,
            )

        products = fit()
        self.assertEqual(len(products), 2)
        formation = next(bed for bed, _ in products if bed.gauge_m == 1.52)
        axis = shapely.LineString(formation.centreline)
        self.assertTrue(axis.dwithin(shapely.Point(-4, -3.6), 0.3))
        self.assertTrue(axis.dwithin(shapely.Point(4, -3.6), 0.3))
        self.assertLessEqual(axis.distance(shapely.Point(0, -3.17)), 0.201)
        self.assertLess(
            formation.footprint.intersection(products[0][0].footprint).area, 1e-6
        )

        obstruction = shapely.box(-2, -8, 2, -2)
        self.assertTrue(
            all(
                bed.footprint.intersection(obstruction).area < 1e-6
                for bed, _ in fit((obstruction,))
            )
        )

    def test_join_at_bank_requires_a_shared_course_and_a_clear_grade(self):
        extent = shapely.box(-30, -8, 30, 8)
        route = shapely.LineString([(-20, 0), (20, 0)])
        empty = shapely.Polygon()

        def height(xy):
            return 0.01 * xy[:, 0]

        def fit(x0, x1):
            axis = shapely.LineString([(x0, 0), (x1, 0)])
            return plan_surface_rail((), extent, height, blocked=(), routes=(axis,))

        ground, bank = fit(-20, 0), fit(1.3, 20)

        def join(courses, blocked=empty):
            return join_bank_rail(
                ground,
                bank,
                courses,
                blocked,
                extent,
                height,
                (),
                (),
                default_rail_design,
            )

        accepted = join((route,))
        self.assertEqual(len(accepted), 3)
        self.assertIs(accepted[0][1], ground[0][1])
        self.assertLess(
            sum(
                first[0].footprint.intersection(second[0].footprint).area
                for i, first in enumerate(accepted)
                for second in accepted[i + 1 :]
            ),
            1e-6,
        )
        sample = _rail_head_sampler(accepted)
        stations = np.arange(-0.049, 1.45, 0.05)
        for rail in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
            z = sample(np.c_[stations, np.full_like(stations, rail)])
            self.assertTrue(np.isfinite(z).all())
            np.testing.assert_allclose(
                z,
                height(np.c_[stations, np.zeros_like(stations)])
                + BALLAST_DEPTH
                + RAIL_TOP_ABOVE_BED,
                atol=1e-6,
            )
        self.assertEqual(len(join((route,), shapely.box(0.2, -3, 1.1, 3))), 2)
        self.assertEqual(len(join((shapely.LineString([(-20, 0), (0, 0)]),))), 2)

    def test_surface_rail_uses_fitted_bank_and_respects_its_pavement(self):
        def raised_bank(*args, **kwargs):
            site = fit_water_crossing_site(*args, **kwargs)
            bank = args[1].intersection(shapely.box(-40, -5, 40, 20))
            rim = np.asarray(bank.exterior.coords)[:4]
            mesh = Mesh(np.c_[rim, np.full(4, 1.0)], [[0, 1, 2], [0, 2, 3]])
            return replace(
                site, junctions=(BridgeJunction(bank, mesh),), junction_area=bank
            )

        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-30, y), (30, y)]),
                    {"class": "rail"},
                )
                for y in (-10, 0, 10)
            ]
            + [
                (
                    "transportation",
                    shapely.LineString([(-30, 10), (30, 10)]),
                    {"class": "primary"},
                )
            ],
        )
        with patch(
            "outshine.world.ground_contacts.fit_water_crossing_site", raised_bank
        ):
            world = assemble(source, 40)
        rail = indexed_surface_elevations(world["rail head"])
        stations = np.linspace(-29, 29, 59)
        offset = RAIL_HEAD_SPACING_M / 2
        for head in (-offset, offset):
            np.testing.assert_allclose(
                rail(np.c_[stations, np.full_like(stations, head)]),
                1 + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                atol=1e-6,
            )
            np.testing.assert_allclose(
                rail(np.c_[stations, np.full_like(stations, -10 + head)]),
                BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                atol=1e-6,
            )
            self.assertFalse(
                np.isfinite(
                    rail(np.c_[stations, np.full_like(stations, 10 + head)])
                ).any()
            )

    def test_compound_seed_claims_each_intersecting_source_course(self):
        courses = tuple(
            shapely.LineString(coords)
            for coords in (
                [(0, 0), (4, 0)],
                [(2, 1.5), (7, 1.5)],
                [(5, 3), (10, 3)],
            )
        )
        patches = tuple(
            (TrackLayout((axis,), ()), route_area(axis, 3.3)) for axis in courses
        )
        memberships = (frozenset({0}), frozenset({1}), frozenset({2}))
        tracks = shapely.STRtree(courses)
        self.assertEqual(
            _track_patch_group(patches, (0,), memberships, tracks), (0, 1, 2)
        )
        self.assertFalse(_track_patch_group(patches[:2], (0,), memberships[:2], tracks))

    def test_compound_extension_claims_a_sleeper_overlap_outside_the_axis(self):
        recipe = RailRecipe()
        half = BALLAST_WIDTH / 2
        reach = recipe.sleeper_length_m / 2 + rail_foot_reach(recipe.gauge_m)
        offset = (half + reach) / 2
        courses = (
            shapely.LineString([(-12, 0), (0, 0)]),
            shapely.LineString([(0, 0), (20, 0)]),
            shapely.LineString([(10, offset), (26, offset)]),
        )
        patches = tuple(
            (TrackLayout((axis,), ()), route_area(axis, BALLAST_WIDTH))
            for axis in courses
        )
        memberships = tuple(frozenset({i}) for i in range(len(courses)))
        tracks = shapely.STRtree(courses)
        self.assertFalse(patches[1][1].intersects(courses[2]))
        self.assertFalse(
            _track_patch_group(patches[:2], (0, 1), memberships[:2], tracks)
        )
        self.assertEqual(
            _track_patch_group(patches, (0, 1), memberships, tracks), (0, 1, 2)
        )

    def test_shared_formation_keeps_ground_rails_at_the_handoff(self):
        line = shapely.LineString([(-9, 0), (9, 0)])
        footprint = route_area(line, 3.3)
        formation = SimpleNamespace(
            footprint=footprint, running_axes=(line,), gauge_m=RailRecipe().gauge_m
        )
        rebuild = SimpleNamespace(
            land_bed=shapely.box(0, -2, 9, 2),
            deck_bed=shapely.Polygon(),
            retained_ground=(),
            formation=SimpleNamespace(running_axes=()),
        )

        def rail(start, end, elevation):
            hardware, _ = build_rail_hardware([[start, 0], [end, 0]], elevation)
            return "rail head", hardware.rails.vertices, hardware.rails.triangles

        previous = ((formation, (rail(-9, 9, 0),)),)
        connected = ((formation, (rail(-9, 0, 0), rail(0, 9, 0))),)
        stepped = ((formation, (rail(-9, 0, 0), rail(0, 9, 0.1))),)
        gap = ((formation, (rail(-9, 0, 0), rail(1, 9, 0))),)
        self.assertTrue(preserves_ground_rail_routes(rebuild, previous, connected))
        self.assertFalse(preserves_ground_rail_routes(rebuild, previous, stepped))
        gaps = []
        self.assertFalse(
            preserves_ground_rail_routes(rebuild, previous, gap, gaps=gaps)
        )
        (uncovered,) = gaps
        self.assertGreater(uncovered.length, 0.9)
        self.assertLess(uncovered.length, 1.2)
        self.assertTrue(line.covers(uncovered))
        gaps.clear()
        self.assertFalse(
            preserves_ground_rail_routes(rebuild, previous, stepped, gaps=gaps)
        )
        self.assertEqual(gaps, [])

    def test_coverage_checks_supported_realignment_and_actual_gaps(self):
        line = shapely.LineString([(0, 0), (48, 0)])
        rim = shapely.box(0, -2, 48, 2)
        old = SimpleNamespace(
            footprint=rim, running_axes=(line,), gauge_m=RailRecipe().gauge_m
        )

        def products(axis):
            rails, _ = build_rail_hardware(axis.coords, 0.0)
            return (("rail head", rails.rails.vertices, rails.rails.triangles),)

        previous = ((old, products(line)),)
        realigned = shapely.LineString(
            [(0, 0), (7, 0), (18, 0.15), (29, 0.15), (41, 0), (48, 0)]
        )
        axes = (
            shapely.LineString(realigned.coords[:3]),
            shapely.LineString(realigned.coords[2:]),
        )
        new = SimpleNamespace(footprint=rim, running_axes=axes, gauge_m=old.gauge_m)
        fork = SimpleNamespace(
            formation=new, land_bed=rim, deck_bed=shapely.Polygon(), retained_ground=()
        )
        self.assertTrue(
            preserves_ground_rail_routes(fork, previous, ((new, products(realigned)),))
        )
        pieces = (
            shapely.LineString(realigned.coords[:3]),
            shapely.LineString(realigned.coords[3:]),
        )
        missing = ((new, tuple(mesh for axis in pieces for mesh in products(axis))),)
        self.assertFalse(preserves_ground_rail_routes(fork, previous, missing))

    def test_bridge_turnout_selects_the_existing_ground_route(self):
        main = shapely.LineString([(0, 0), (40, 0)])
        diverging = shapely.LineString([(0, 0), (10, 0), (32, 3)])
        layout = TrackLayout((), (Turnout((), main, diverging),))
        area = shapely.union_all(
            shapely.buffer(
                layout.axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
            )
        )

        def height(xy):
            return np.zeros(len(xy))

        fitted = fit_rail_bed(area, layout, layout.axes, height, (), ())
        self.assertIsNotNone(fitted)
        formation, drawn = fitted.product()
        self.assertEqual(formation.running_axes, (main,))
        fork = DeckRailFork(
            None,
            main,
            shapely.Polygon(),
            area,
            formation,
            drawn,
            main,
            handoff=SimpleNamespace(formation=formation),
        )
        gap = shapely.LineString([(16, 18 / 22), (26, 48 / 22)])
        alternate = retune_fork_to_ground_routes(fork, (gap,))
        self.assertIsNotNone(alternate)
        self.assertEqual(alternate.formation.running_axes, (diverging,))
        self.assertIs(alternate.formation.surface, formation.surface)
        short = shapely.LineString([(16, 18 / 22), (17, 21 / 22)])
        self.assertIsNone(retune_fork_to_ground_routes(fork, (short,)))
        self.assertIsNone(retune_fork_to_ground_routes(fork, (gap, main)))

        crossover = DeckRailTurnout(main, -1, area, layout.turnouts[0], fitted.hardware)
        fork = replace(fork, crossover=crossover)
        ground_axis = shapely.LineString([(32, 3), (44, 4.64)])
        ground = replace(formation, running_axes=(ground_axis,))
        previous = ((ground, ()),)
        alternate = retune_fork_to_ground_routes(fork, (), previous=previous)
        self.assertIsNotNone(alternate)
        self.assertEqual(alternate.formation.running_axes, (diverging,))
        self.assertIsNone(
            retune_fork_to_ground_routes(alternate, (), previous=previous)
        )

    def test_refitted_handoff_keeps_both_rails_at_a_skewed_terminal(self):
        def formation(line, z):
            footprint = route_area(line, BALLAST_WIDTH)
            rim = np.asarray(footprint.exterior.coords[:-1])
            surface = SurfaceSampler(
                Mesh(np.c_[rim, np.full(len(rim), z)], [[0, 1, 2], [0, 2, 3]])
            )
            return RailFormation(footprint, np.asarray(line.coords), surface)

        axis = shapely.LineString([(-25, 0), (0, 0)])
        prior = shapely.LineString([(-10, -0.49995), (36, 1.80005)])
        retained = formation(prior, BALLAST_DEPTH)
        hardware, _ = build_rail_hardware(retained.centreline, BALLAST_DEPTH)
        previous = (
            (
                retained,
                (("rail head", hardware.rails.vertices, hardware.rails.triangles),),
            ),
        )
        provisional = replace(formation(axis, 0.38), layout=TrackLayout((axis,), ()))
        deck = shapely.box(-30, -4, -25, 4)
        carried = formation(shapely.LineString([(-29, 0), (-25, 0)]), 0.38)
        pin = RailBallastAnchor(
            axis, shapely.LineString([(-25, -1.65), (-25, 1.65)]), carried.surface
        )
        plan = RailForkHandoff(
            provisional, pin, shapely.Polygon(), shapely.box(-40, -8, 45, 8), deck
        )

        def ground_height(xy):
            return np.zeros(len(xy))

        def deck_height(xy):
            return np.full(len(xy), 0.2)

        result = fit_rail_fork_handoff(
            plan,
            previous,
            ground_height,
            (),
            (),
            deck=deck,
            deck_height=deck_height,
        )
        self.assertIsNotNone(result)
        bed, (tail,) = result
        handoff, after = tail[0].centreline[:2]
        heading = after - handoff
        heading /= np.linalg.norm(heading)
        lateral = heading[::-1] * [-1, 1] * RAIL_HEAD_SPACING_M / 2
        stations = np.array([-0.02, 0.02, 0.2])
        xy = handoff + stations[:, None, None] * heading + np.stack((-lateral, lateral))
        actual = _rail_head_sampler((bed.product(), tail))(xy.reshape(-1, 2)).reshape(
            -1, 2
        )
        expected = _rail_head_sampler(previous)(xy.reshape(-1, 2)).reshape(-1, 2)
        self.assertTrue(np.isfinite(actual).all())
        np.testing.assert_allclose(actual[1:], expected[1:], atol=4e-6)
        self.assertLess(
            np.max(np.abs(actual[1] - actual[0])), 0.04 * MAXIMUM_RAIL_GRADE
        )
        self.assertLess(
            bed.formation.footprint.intersection(tail[0].footprint).area, 1e-6
        )
        self.assertIsNone(
            fit_rail_fork_handoff(
                replace(plan, blocked=shapely.box(1, -4, 12, 4)),
                previous,
                ground_height,
                (),
                (),
                deck=deck,
                deck_height=deck_height,
            )
        )

    def test_diamond_handoff_refits_two_exits_and_keeps_the_short_tail(self):
        stock = shapely.LineString([(-36, 0), (36, 0)])
        crossing = shapely.LineString([(0, -25), (0, 25)])
        layout = TrackLayout((), (), (RailDiamond(frozenset(), (stock, crossing)),))
        deck = shapely.box(-44, -4, -36, 4)

        def ground(xy):
            return np.zeros(len(xy))

        def deck_height(xy):
            return np.full(len(xy), 0.2)

        def ordinary(axis, elevation):
            outline = route_area(axis, BALLAST_WIDTH)
            rim = np.asarray(outline.exterior.coords[:-1])
            surface = SurfaceSampler(
                Mesh(np.c_[rim, np.full(len(rim), elevation)], [(0, 1, 2), (0, 2, 3)])
            )
            hardware, _ = build_rail_hardware(axis.coords, elevation)
            rails = hardware.rails
            return (
                RailFormation(outline, np.asarray(axis.coords), surface),
                (("rail head", rails.vertices, rails.triangles),),
            )

        carried, _ = ordinary(
            shapely.LineString([(-44, 0), (-36, 0)]), BALLAST_DEPTH + 0.2
        )
        half = BALLAST_WIDTH / 2
        deck_anchor = RailBallastAnchor(
            stock, shapely.LineString([(-36, -half), (-36, half)]), carried.surface
        )
        provisional = fit_rail_bed(
            ballast_area(layout.axes),
            layout,
            layout.axes,
            ground,
            (),
            (),
            anchors=(deck_anchor,),
        )
        self.assertIsNotNone(provisional)
        plan = RailForkHandoff(
            provisional.formation,
            deck_anchor,
            shapely.Polygon(),
            shapely.box(-48, -28, 46, 43),
            deck,
        )
        previous = (
            ordinary(shapely.LineString([(27, 0), (37, 0)]), BALLAST_DEPTH),
            ordinary(shapely.LineString([(0, 18), (0, 40)]), BALLAST_DEPTH),
        )
        result = fit_rail_fork_handoff(
            plan, previous, ground, (), (), deck=deck, deck_height=deck_height
        )
        self.assertIsNotNone(result)
        bed, tails = result
        self.assertEqual(len(tails), 2)
        self.assertEqual(bed.layout.diamonds, layout.diamonds)
        self.assertEqual(
            {tuple(tail.centreline[0]) for tail, _ in tails}, {(36, 0), (0, 25)}
        )
        levels = _rail_head_sampler((bed.product(), *tails))
        offset = RAIL_HEAD_SPACING_M / 2
        for side in (-offset, offset):
            for xy in (
                [(35.99, side), (36.01, side), (36.9, side)],
                [(side, 24.99), (side, 25.01), (side, 32)],
            ):
                np.testing.assert_allclose(
                    levels(np.asarray(xy)),
                    BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                    atol=1e-3,
                )

    def test_ground_fork_replaces_only_the_end_of_the_carried_rail(self):
        ground = ("rail", 0, "", "", False)
        mouth, stock, spur = (RouteNode((n << 35, 0), ground) for n in range(3))
        locations = {
            geography(mouth.point): (0, 0),
            geography(stock.point): (145, 0),
            geography(spur.point): (145, 12),
        }
        courses = tuple(
            (
                (mouth, node),
                shapely.LineString([(0, 0), locations[geography(node.point)]]),
            )
            for node in (stock, spur)
        )
        line = shapely.LineString([(-44, 0), (0, 0)])
        footprint = shapely.box(-44, -4, 0, 4)
        deck = ElevatedRailDeck(
            footprint,
            (line,),
            (line,),
            (),
            np.array([1.0, 0.0]),
            3.0,
            "rail",
            ((1, footprint),),
        )
        graph = SimpleNamespace(
            portals=(),
            rail_paths=(),
            rail_bridge_forks=(
                RouteRailBridgeFork(
                    mouth,
                    replace(mouth, domain=("rail", 1, "bridge", "", False)),
                    (stock.point, spur.point),
                ),
            ),
        )
        source = SimpleNamespace(
            metric=lambda lon, lat: np.asarray(
                [locations[x, y] for x, y in np.broadcast(lon, lat)]
            ),
            rail_design_for=lambda _: SimpleNamespace(track=deck.track_recipe(line)),
        )
        height = lambda xy: np.zeros(len(xy))
        extent = shapely.box(-60, -8, 130, 24)
        empty = shapely.Polygon()
        (fork,) = connect_elevated_rail_forks(
            source, (deck,), {}, courses, graph, extent, empty, height, (), ()
        )
        west = np.array([[-44.0, 0], [-57.0, 0]])
        approach = SimpleNamespace(
            centreline=west,
            footprint=route_area(shapely.LineString(west), 3.3),
            heights=lambda xy: np.full(len(xy), deck.elevation + BALLAST_DEPTH),
        )
        meshes = MeshBuffers()
        draw_elevated_rail(
            meshes,
            deck,
            height,
            {(line, 0): approach},
            {},
            fork.formation.deck_hardware,
            forks=(fork,),
        )
        for material, vertices, faces in fork.products:
            meshes.add(material, vertices, faces)
        rail = indexed_surface_elevations(meshes["rail head"])
        x = np.linspace(-56, 115, 1711)
        for y in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
            self.assertTrue(np.isfinite(rail(np.c_[x, np.full_like(x, y)])).all())
        self.assertLess(fork.land_bed.intersection(deck.footprint).area, 1e-6)

        coincident = shapely.LineString([(-44, 0), (-1, 0.15)])
        duplicate = replace(deck, tracks=(line, coincident))
        (merged,) = connect_elevated_rail_forks(
            source, (duplicate,), {}, courses, graph, extent, empty, height, (), ()
        )
        self.assertEqual(merged.aliases, (coincident,))
        deduplicated = MeshBuffers()
        draw_elevated_rail(
            deduplicated,
            duplicate,
            height,
            {(line, 0): approach},
            {},
            merged.formation.deck_hardware,
            forks=(merged,),
        )
        for material, vertices, faces in merged.products:
            deduplicated.add(material, vertices, faces)
        for expected, actual in zip(
            meshes["rail head"], deduplicated["rail head"], strict=True
        ):
            np.testing.assert_array_equal(expected, actual)

        separate = shapely.LineString([(-44, 1), (-1, 1)])
        blocked = replace(deck, tracks=(line, separate))
        self.assertFalse(
            connect_elevated_rail_forks(
                source, (blocked,), {}, courses, graph, extent, empty, height, (), ()
            )
        )

    def test_portal_frames_can_be_offset_without_increasing_their_span(self):
        line = shapely.LineString([(-50, 0), (50, 0)])
        floor = line.buffer(2.2, cap_style="flat")
        blocked = shapely.box(-58, -1.5, 58, 14)
        site = shapely.box(-60, -24, 60, 24)
        empty = shapely.Polygon()
        supports, _, headers = support_footprints(
            floor, line, blocked, empty, (line,), frame_domain=site
        )
        self.assertTrue(headers)
        self.assertTrue(shapely.disjoint(supports, blocked).all())
        self.assertLessEqual(
            max(header.area / 1.5 - 1.5 for header in headers), FRAME_SPAN_M
        )
        too_wide = shapely.box(-58, -1.5, 58, 19)
        self.assertIsNone(
            support_footprints(floor, line, too_wide, empty, (line,), frame_domain=site)
        )

    def test_upper_rail_uses_paired_supports_outside_the_lower_train_space(self):
        subway = {"class": "transit", "subclass": "subway", "brunnel": "bridge"}
        lower_axis = shapely.LineString([(-55, 0), (55, 0)])
        upper_axis = shapely.LineString([(-50, 0), (50, 0)])
        road = shapely.LineString([(0, -20), (0, 20)])
        features = (
            ("transportation", lower_axis, subway | {"layer": 2}),
            ("transportation", upper_axis, subway | {"layer": 3}),
            ("transportation", road, {"class": "minor"}),
        )
        height = lambda xy: np.zeros(len(xy))
        vertices, quads = terrain_grid(SimpleNamespace(height=height), 65)
        empty = shapely.Polygon()
        lower, upper = plan_elevated_rail(
            features,
            shapely.box(-65, -65, 65, 65),
            empty,
            (),
            empty,
            vertices,
            quads,
            height,
        )
        self.assertGreater(len(upper.headers), 0)
        self.assertFalse(shapely.intersects(upper.supports, lower.footprint).any())
        self.assertTrue(shapely.covers(upper.superstructure, upper.supports).all())
        self.assertGreaterEqual(upper.elevation - SLAB_DEPTH, lower.clearance_top)
        meshes = MeshBuffers()
        draw_elevated_rail(meshes, upper, height, {}, {})
        x, y = upper.headers[0].intersection(upper_axis).centroid.coords[0]
        elevation = support_height(meshes["bridge deck"], (x, y))
        self.assertAlmostEqual(elevation.min(), upper.elevation - SLAB_DEPTH)

    def test_railway_arch_leaves_waterway_clear_between_dry_bearings(self):
        water = shapely.box(-45, -150, 45, 150)
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.where(abs(xy[:, 0]) < 45, -2.0, 2.5),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                ("water", water, {"class": "river"}),
                (
                    "transportation",
                    shapely.box(-52, -5.2, 52, 5.2),
                    bridge | {"class": "bridge"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-110, y), (110, y)]),
                        bridge | {"class": "transit", "subclass": "subway"},
                    )
                    for y in (-3, 3)
                ),
                (
                    "transportation",
                    shapely.LineString([(0, -115), (0, 115)]),
                    {"class": "ferry"},
                ),
            ],
        )
        plan = [WaterBody(water, 0)]
        world = assemble(source, 120, water_plan=plan)
        self.assertNotIn("road", world)
        water_top = np.asarray(world["water"][0])[:, 2].max()
        for x in np.linspace(-49, 49, 35):
            for y in (-3, 3):
                np.testing.assert_allclose(
                    support_height(world["rail ballast"], (x, y)).max(),
                    water_top + 6.0 + SLAB_DEPTH + 0.15 + 0.18,
                )
                self.assertGreaterEqual(
                    support_height(world["bridge deck"], (x, y)).min(), 6.0
                )
        metal, _ = world["bridge metal"]
        self.assertGreater(np.asarray(metal)[:, 2].max(), 20.0)
        partial_crop = assemble(source, 35, water_plan=plan)
        self.assertNotIn("bridge deck", partial_crop)
        self.assertNotIn("road", partial_crop)

        one_bank = shapely.box(-45, -150, 125, 150)
        source.features[0] = ("water", one_bank, {"class": "river"})
        bank_only = assemble(source, 120, water_plan=[WaterBody(one_bank, 0)])
        ballast = bank_only["rail ballast"]
        self.assertGreater(support_height(ballast, (-70, 3)).size, 0)
        self.assertEqual(support_height(ballast, (0, 3)).size, 0)

    def test_contextual_rail_checks_water_off_axis_only_when_fitting_supports(self):
        axis = shapely.LineString([(-40, 0), (205, 0)])
        tags = {"class": "transit", "subclass": "subway", "brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            viaduct_context=(("transportation", axis, tags),),
            road_terrain=SimpleNamespace(vectors={}, grid=lambda radius: ((), ())),
            covered_height=lambda xy: np.zeros(len(xy)),
        )
        extent = shapely.box(-100, -100, 190, 100)
        pond = WaterBody(shapely.box(25, 1, 30, 2), 0.)
        river = WaterBody(shapely.box(40, -150, 130, 150), 0.)
        module = "outshine.world.rail_approach_context"
        with patch(module + "._water_span_workspace") as workspace:
            self.assertFalse(plan_contextual_water_decks(
                source, extent, (pond,), (), (), shapely.Polygon(), (),
            ))
            workspace.assert_not_called()
        with patch(module + ".plan_elevated_rail", return_value=[]) as plan:
            plan_contextual_water_decks(
                source, extent, (pond, river), (), (), shapely.Polygon(), (),
            )
            plan.assert_called_once()
            water = plan.call_args.args[2]
            self.assertTrue(water.covers(pond.footprint))
            self.assertTrue(water.covers(river.footprint))

    def test_wet_rail_span_uses_dry_bearings_beyond_the_draw_extent(self):
        water = shapely.box(40, -150, 130, 150)
        tags = {
            "class": "transit",
            "subclass": "subway",
            "brunnel": "bridge",
            "layer": 1,
        }
        tracks = tuple(
            ("transportation", shapely.LineString([(-40, y), (205, y)]), tags)
            for y in (-3, 3)
        )
        source = SimpleNamespace(
            height=lambda xy: np.where((xy[:, 0] > 40) & (xy[:, 0] < 130), -2.0, 0.0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            road_terrain=SimpleNamespace(vectors={}),
            viaduct_context=tracks,
        )
        source.road_terrain.grid = partial(terrain_grid, source)
        source.covered_height = source.height
        bodies = (WaterBody(water, 0.0),)
        extents = (shapely.box(-100, -100, 100, 100), shapely.box(-10, -100, 190, 100))
        first, second = (
            plan_contextual_water_decks(
                source, extent, bodies, (), (), shapely.Polygon(), ()
            )[0]
            for extent in extents
        )
        self.assertTrue(first.footprint.equals_exact(second.footprint, 1e-8))
        np.testing.assert_allclose(first.arch.ribs, second.arch.ribs)
        np.testing.assert_allclose(first.support_sole_m, second.support_sole_m)
        self.assertGreaterEqual(min(first.support_sole_m), -2.0)
        self.assertLess(min(first.support_sole_m), 0.0)
        self.assertTrue(any(pier.bounds[0] > 130 for pier in first.supports))
        self.assertTrue(all(pier.disjoint(water) for pier in first.supports))
        for route in first.tracks:
            self.assertAlmostEqual(route.intersection(water).length, 90.0)

        source.viaduct_context = tuple(
            (name, axis.intersection(extents[0]), tags) for name, axis, tags in tracks
        )
        self.assertFalse(
            plan_contextual_water_decks(
                source, extents[0], bodies, (), (), shapely.Polygon(), ()
            )
        )

    def test_close_bends_share_an_arc_without_moving_the_bridge_joints(self):
        source = shapely.LineString([(0, 0), (10, 0), (13, 1), (22, 8)])
        curve = deck_curve(source, RailRecipe())
        points = np.asarray(curve.coords)
        np.testing.assert_allclose(points[[0, -1]], np.asarray(source.coords)[[0, -1]])
        edges = np.diff(points, axis=0)
        directions = edges / np.linalg.norm(edges, axis=1)[:, None]
        expected = np.diff(source.coords, axis=0)[[0, -1]]
        np.testing.assert_allclose(
            directions[[0, -1]],
            expected / np.linalg.norm(expected, axis=1)[:, None],
            atol=1e-7,
        )
        cosine = np.sum(directions[:-1] * directions[1:], axis=1)
        self.assertGreaterEqual(
            cosine.min(), 2 * (1 - TURN_CHORD_ERROR_M / MINIMUM_TURN_RADIUS_M) ** 2 - 1
        )
        reverse = deck_curve(source.reverse(), RailRecipe())
        self.assertLess(curve.hausdorff_distance(reverse), 1e-6)

    def test_tight_corner_does_not_move_a_connected_bridge_port(self):
        axis = shapely.LineString([(0, 0), (1, 0), (1, 10)])
        self.assertEqual(deck_curve(axis, RailRecipe()), axis)

    def test_deck_bend_does_not_squeeze_a_neighbouring_track(self):
        axis = shapely.LineString([(-20, 0), (0, 0), (20, 10)])
        neighbour = shapely.LineString([(-20, 3.2), (-0.8, 3.2), (19.2, 13.2)])
        self.assertLess(
            deck_curve(axis, RailRecipe()).distance(neighbour), axis.distance(neighbour)
        )
        self.assertEqual(deck_curve(axis, RailRecipe(), [neighbour]), axis)

    def test_light_rail_bend_uses_one_deck_across_the_mapped_layer_change(self):
        first = shapely.LineString([(-40, 0), (0, 0)])
        second = shapely.LineString([(0, 0), (30, 15)])
        crossing = shapely.LineString([(-20, -22), (-20, 20)])
        transit = {"class": "transit", "subclass": "light_rail", "brunnel": "bridge"}
        features = [
            ("transportation", first, transit | {"layer": 1}),
            ("transportation", second, transit | {"layer": 2, "gauge": "1000"}),
            ("transportation", crossing, {"class": "secondary"}),
        ]
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)))
        vertices, quads = terrain_grid(source, 60)
        empty = shapely.Polygon()
        extent = shapely.box(-60, -60, 60, 60)
        [deck] = plan_elevated_rail(
            features, extent, empty, (), empty, vertices, quads, source.height
        )
        [course] = deck.tracks
        self.assertLess(course.length, first.length + second.length)
        self.assertGreater(len(course.coords), 3)
        self.assertTrue(deck.footprint.buffer(1e-6).covers(course))
        self.assertEqual([level for level, _ in deck.layer_footprints], [1, 2])
        self.assertTrue(deck.footprint.covers(shapely.Point(0, 0)))
        self.assertGreaterEqual(deck.elevation - SLAB_DEPTH, 4.8)

        meshes = MeshBuffers()
        draw_elevated_rail(meshes, deck, source.height, {}, {})
        self.assertEqual(deck.track_recipe(course).gauge_m, 1.0)
        half_gauge = deck.track_recipe(course).gauge_m / 2
        for side in (-1, 1):
            rail = course.offset_curve(side * half_gauge, join_style="mitre")
            corner = shapely.Point(rail.coords[1])
            station = rail.project(corner)
            for distance in (station - 0.1, station, station + 0.1):
                self.assertTrue(
                    support_height(
                        meshes["rail head"], rail.interpolate(distance).coords[0]
                    ).size
                )

    def test_subway_continues_across_a_layer_change_inside_its_station(self):
        low_roof = shapely.box(-49, -12, -31, 12)
        station = shapely.box(10, -11, 50, 11)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                ("building", low_roof, {"render_height": 3.6}),
                ("building", station, {"render_height": 15}),
                (
                    "building",
                    shapely.box(6, -14, 58, 14),
                    {"hide_3d": True, "render_height": 5},
                ),
                (
                    "transportation",
                    shapely.LineString([(-66, -24), (-66, 24)]),
                    {"class": "minor"},
                ),
                (
                    "transportation",
                    shapely.box(50, -18, 105, 18),
                    {"class": "path", "subclass": "pedestrian"},
                ),
                (
                    "transportation",
                    shapely.LineString([(66, -20), (66, 20)]),
                    {"class": "path", "subclass": "footway"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(start, y), (end, y)]),
                        {
                            "class": "transit",
                            "subclass": "subway",
                            "brunnel": "bridge",
                            "layer": layer,
                        },
                    )
                    for y in (-3, 3)
                    for start, end, layer in ((-110, 30, 1), (30, 110, 2))
                ),
                (
                    "transportation",
                    shapely.box(12, -1, 48, 1),
                    {"class": "path", "subclass": "platform"},
                ),
            ],
        )
        crossing_area = shapely.box(80, -18, 87, 18)
        crossing = WaterCrossing(
            crossing_area,
            WaterSpan(np.array([83.5, -18]), np.array([0, 1]), 36, 0.0, 0.0),
            crossing_area,
            1,
        )
        meshes = assemble(source, 120, crossings=[crossing])
        for x in (-70, -40, 9.99, 10.01, 30, 49.99, 50.01, 75, 84):
            for y in (-3, 3):
                ballast = support_height(meshes["rail ballast"], (x, y)).max()
                self.assertAlmostEqual(ballast, 6.13)
                self.assertAlmostEqual(
                    support_height(meshes["rail head"], (x, y + 1.435 / 2)).max(),
                    ballast + 0.352,
                )
        self.assertGreater(support_height(meshes["bridge deck"], (-40, 0)).min(), 3.6)
        self.assertAlmostEqual(support_height(meshes["paving"], (30, 0)).max(), 7.282)
        self.assertAlmostEqual(support_height(meshes["road"], (84, 0)).max(), 0.0)
        self.assertGreater(support_height(meshes["bridge deck"], (66, 0)).min(), 2.7)
        high_crossing = replace(crossing, span=replace(crossing.span, elevation=3.0))
        blocked = assemble(source, 120, crossings=[high_crossing])
        self.assertEqual(support_height(blocked["rail ballast"], (84, 3)).size, 0)
        self.assertGreater(support_height(blocked["rail ballast"], (-40, 3)).size, 0)

        source.features.pop()
        closed = assemble(source, 120)
        self.assertEqual(support_height(closed["rail ballast"], (30, 3)).size, 0)
        self.assertGreater(support_height(closed["rail ballast"], (75, 3)).size, 0)

    def test_curved_subway_crossing_stays_inside_its_track_corridor(self):
        inner = shapely.LineString(
            [(-60, -40), (-25, -39), (0, -26), (18, 0), (26, 35), (27, 58)]
        )
        outer = inner.offset_curve(5, join_style="mitre")
        tags = {"class": "transit", "subclass": "subway", "brunnel": "bridge"}
        road = shapely.LineString([(-24, -26), (46, -26)])
        ground_rail = shapely.LineString([(-40, -66), (-40, -20)])
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                ("transportation", inner, tags),
                ("transportation", outer, tags),
                ("transportation", road, {"class": "minor"}),
                ("transportation", ground_rail, {"class": "rail"}),
            ],
        )
        terrain, quads = terrain_grid(source, 80)
        empty = shapely.Polygon()
        [deck] = plan_elevated_rail(
            source.features,
            shapely.box(-80, -80, 80, 80),
            empty,
            [],
            empty,
            terrain,
            quads,
            partial(terrain_height, terrain),
        )
        self.assertEqual(len(deck.tracks), 2)
        missed_by_curve = shapely.Point(-17, -5)
        self.assertTrue(deck.footprint.convex_hull.covers(missed_by_curve))
        self.assertFalse(deck.footprint.covers(missed_by_curve))
        road_area = route_area(road, 5.5)
        self.assertTrue(all(not road_area.intersects(pier) for pier in deck.supports))

        meshes = assemble(source, 80)
        for track in (inner, outer):
            for point in shapely.line_interpolate_point(
                track, np.linspace(1, track.length - 1, 15)
            ):
                z = support_height(meshes["rail ballast"], (point.x, point.y))
                self.assertAlmostEqual(z.max(), deck.elevation + 0.18)
        self.assertGreater(len(meshes["rail head"][1]), 0)
        road_top = support_height(meshes["road"], (0, -26)).max()
        self.assertAlmostEqual(road_top, 0)
        self.assertGreaterEqual(deck.elevation - SLAB_DEPTH - road_top, 4.8)
        crossing = inner.intersection(ground_rail)
        heads = support_height(
            meshes["rail head"], (crossing.x + 1.435 / 2, crossing.y)
        )
        lower_head = heads[heads < deck.elevation].max()
        self.assertGreater(lower_head, 0)
        self.assertGreaterEqual(deck.elevation - SLAB_DEPTH - lower_head, 5.4)

    def test_staggered_guard_opens_only_for_a_joined_ballast_face(self):
        tracks = (
            shapely.LineString([(-30, 0), (0, 0)]),
            shapely.LineString([(-30, 3.85), (5, 3.85)]),
        )
        deck = ElevatedRailDeck(
            deck_footprint(tracks), tracks, (), (), np.array([1.0, 0]), 4.0, "rail", ()
        )
        crossing = shapely.box(-1, -20, 1, 20)
        approach = shapely.box(0, -BALLAST_WIDTH / 2, 15, BALLAST_WIDTH / 2)

        def guards(*beds):
            meshes = MeshBuffers()
            draw_elevated_rail(
                meshes,
                deck,
                lambda xy: np.zeros(len(xy)),
                {},
                {},
                guard_openings=rail_guard_openings(deck, shapely.STRtree(beds)),
            )
            vertices, faces = meshes["bridge metal"]
            xy = np.asarray(vertices)[faces][:, :, :2]
            return shapely.convex_hull(shapely.multipoints(xy))

        passage = shapely.box(0.1, -1.4, 5, 1.4)
        self.assertTrue(shapely.intersects(guards(crossing), passage).any())
        joined = guards(approach, crossing)
        self.assertFalse(shapely.intersects(joined, approach).any())
        self.assertTrue(shapely.intersects(joined, shapely.box(1, 5.9, 4, 6.1)).any())

    def test_parallel_tracks_share_dry_deck_and_clear_the_road(self):
        tracks = [shapely.LineString([(-15, y), (15, y)]) for y in (-3, 3)]
        road = shapely.LineString([(0, -20), (0, 20)])
        continuations = [
            (
                "transportation",
                shapely.LineString([(15, y), (32, y)]),
                {"class": "rail"},
            )
            for y in (-3, 3)
        ]
        source = SimpleNamespace(
            height=lambda xy: 0.01 * xy[:, 1],
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                *(
                    ("transportation", line, {"class": "rail", "brunnel": "bridge"})
                    for line in tracks
                ),
                ("transportation", road, {"class": "minor"}),
                *continuations,
            ],
        )
        terrain, quads = terrain_grid(source, 40)
        empty = shapely.Polygon()
        [deck] = plan_elevated_rail(
            source.features,
            shapely.box(-40, -40, 40, 40),
            empty,
            [],
            empty,
            terrain,
            quads,
            partial(terrain_height, terrain),
        )
        self.assertEqual(len(deck.tracks), 2)
        self.assertAlmostEqual(deck.elevation, 5.2 * 0.01 + 4.8 + SLAB_DEPTH + 0.15)
        road_area = route_area(road, 5.5)
        self.assertEqual({np.sign(pier.centroid.x) for pier in deck.supports}, {-1, 1})
        self.assertTrue(all(not road_area.intersects(pier) for pier in deck.supports))

        meshes = assemble(source, 40)
        for station in np.linspace(-14.9, 14.9, 11):
            underside, top = sorted(
                set(support_height(meshes["bridge deck"], (station, 0)))
            )
            self.assertAlmostEqual(top, deck.elevation)
            self.assertAlmostEqual(top - underside, SLAB_DEPTH)
        self.assertAlmostEqual(support_height(meshes["road"], (0, 0)).max(), 0)
        self.assertGreater(len(meshes["rail head"][1]), 0)
        self.assertGreater(len(meshes["rail sleeper"][1]), 0)

    def test_short_mapped_crossover_uses_the_existing_deck(self):
        stock = shapely.LineString([(-52, 0), (52, 0)])
        branch = shapely.LineString([(38, -0.016), (52, -0.52)])
        road = shapely.LineString([(0, -16), (0, 16)])
        rail = {"class": "rail", "brunnel": "bridge"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                ("transportation", stock, rail),
                ("transportation", branch, rail | {"service": "crossover"}),
                ("transportation", road, {"class": "minor"}),
            ],
        )
        terrain, quads = terrain_grid(source, 60)
        empty = shapely.Polygon()
        [deck] = plan_elevated_rail(
            source.features,
            shapely.box(-60, -60, 60, 60),
            empty,
            [],
            empty,
            terrain,
            quads,
            partial(terrain_height, terrain),
        )
        [turnout] = deck.turnouts
        self.assertEqual(deck.tracks, (stock,))
        self.assertEqual(turnout.turnout.branch.coords[-1], branch.coords[-1])
        self.assertTrue(deck.footprint.buffer(1e-6).covers(turnout.footprint))
        self.assertEqual(turnout.hardware.positions, (False,))

        ground = ("rail", 0, "", "", False)
        elevated = ("rail", 1, "bridge", "", False)
        nodes = tuple(RouteNode((i << 35, 0), ground) for i in range(4))
        rail_mode = frozenset(("rail",))
        portals = tuple(
            RoutePortal(
                nodes[i],
                replace(nodes[i], domain=elevated),
                nodes[i + 1].point,
                (-1, 0),
                rail_mode,
                rail_mode,
            )
            for i in (0, 2)
        )
        continuations = (
            (nodes[:2], shapely.LineString([(52, 0), (81, 0)])),
            (nodes[2:], shapely.LineString([(52, -0.52), (82, -2)])),
        )
        self.assertIsNone(
            deck_turnout_courses(continuations, portals[:1], turnout.turnout)
        )
        courses = deck_turnout_courses(continuations, portals, turnout.turnout)
        [joined] = track_layout(courses, 0.2).turnouts
        self.assertEqual(
            {joined.main.coords[-1], joined.branch.coords[-1]}, {(81, 0), (82, -2)}
        )
        self.assertEqual(joined.main.coords[0], turnout.turnout.main.coords[0])

        world = assemble(source, 60)
        rail_head = indexed_surface_elevations(world["rail head"])
        x = np.unique(
            np.r_[np.linspace(-51.99, 51.99, 240), turnout.turnout.main.coords[0][0]]
        )
        offset = RAIL_HEAD_SPACING_M / 2
        expected = deck.elevation + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
        for side in (-offset, offset):
            np.testing.assert_allclose(
                rail_head(np.c_[x, np.full_like(x, side)]), expected, atol=2e-6
            )
        self.assertTrue(
            np.isfinite(
                rail_head(np.array([[51.8, -0.52 + offset], [51.8, -0.52 - offset]]))
            ).all()
        )

    def test_dry_subway_approach_descends_to_the_matching_track_at_bounded_grade(self):
        subway = {"class": "transit", "subclass": "subway"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-15, 0), (15, 0)]),
                    {**subway, "brunnel": "bridge"},
                ),
                (
                    "transportation",
                    shapely.LineString([(15, 0), (250, 0)]),
                    subway,
                ),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "minor"},
                ),
            ],
        )
        source.rail_route = ((-15, 0), (230, 0))
        meshes = assemble(source, 260)
        check_rail_heads(meshes, shapely.LineString(source.rail_route))
        del source.rail_route
        bed = meshes["rail ballast"]
        stations = np.r_[14.9999, 15.0001, np.arange(16.0, 228, 3)]
        z = [support_height(bed, (x, 0)).max() for x in stations]
        self.assertAlmostEqual(z[0], z[1], places=5)
        self.assertLessEqual(np.max(abs(np.diff(z)) / np.diff(stations)), 0.030001)
        self.assertLess(z[-1], 0.24)
        self.assertEqual(support_height(meshes["ground"], (100, 0)).size, 0)

        subway["subclass"] = "light_rail"
        mismatched = assemble(source, 260)
        self.assertEqual(support_height(mismatched["rail ballast"], (100, 0)).size, 0)
        subway["subclass"] = "subway"

        source.features.append(
            (
                "transportation",
                shapely.LineString([(75, -20), (75, 20)]),
                {"class": "minor"},
            )
        )
        blocked = assemble(source, 260)
        self.assertEqual(support_height(blocked["rail ballast"], (100, 0)).size, 0)
        self.assertAlmostEqual(support_height(blocked["road"], (75, 0)).max(), 0)

    def test_light_rail_smooths_a_group_of_close_mapped_bend_knots(self):
        mapped = np.array(
            [
                [0, 0],
                [19.851, 31.615],
                [30.769, 54.338],
                [34.740, 69.652],
                [57.569, 175.365],
                [62.035, 199.077],
                [62.035, 205.499],
                [59.554, 211.921],
                [57.072, 216.861],
                [53.598, 220.319],
                [41.688, 226.246],
                [-23.879, 241.507],
            ]
        )
        source = shapely.LineString(mapped)
        fitted = _light_rail_curve(source, BALLAST_WIDTH)
        self.assertIsNotNone(fitted)
        self.assertLess(shapely.hausdorff_distance(source, fitted), BALLAST_WIDTH / 2)
        xy = np.asarray(fitted.coords)
        np.testing.assert_array_equal(xy[[0, -1]], mapped[[0, -1]])
        fitted_tangents = np.diff(xy, axis=0)[[0, -1]]
        mapped_tangents = np.diff(mapped, axis=0)[[0, -1]]
        np.testing.assert_allclose(
            fitted_tangents / np.linalg.norm(fitted_tangents, axis=1)[:, None],
            mapped_tangents / np.linalg.norm(mapped_tangents, axis=1)[:, None],
            atol=1e-10,
        )

    def test_light_rail_approach_fits_past_crop_and_preserves_public_roads(self):
        guide = shapely.LineString([(15, 0), (58, 0), (93, 8), (240, 44)])
        rail = {"class": "transit", "subclass": "light_rail"}
        alias = {"class": "service", "access": "no"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-15, 0), (15, 0)]),
                    rail | {"brunnel": "bridge"},
                ),
                ("transportation", guide, rail),
                ("transportation", guide, alias),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "minor"},
                ),
            ],
        )
        world = assemble(source, 95)
        self.assertTrue(support_height(world["rail ballast"], (40, 0)).size)
        self.assertFalse(support_height(world["road"], (40, 0)).size)
        self.assertAlmostEqual(support_height(world["road"], (0, 0)).max(), 0)
        heads = indexed_surface_elevations(world["rail head"])
        half_pitch = RAIL_HEAD_SPACING_M / 2
        self.assertTrue(np.isfinite(heads([[45, -half_pitch], [45, half_pitch]])).all())
        self.assertLessEqual(np.asarray(world["rail head"][0])[:, 0].max(), 95.000001)

        source.features.append(
            (
                "transportation",
                shapely.LineString([(40, -12), (40, 12)]),
                {"class": "minor"},
            )
        )
        blocked = assemble(source, 95)
        self.assertFalse(support_height(blocked["rail ballast"], (42, 0)).size)
        self.assertAlmostEqual(support_height(blocked["road"], (40, 0)).max(), 0)

    def test_bridge_enters_a_surface_station_before_the_grade_descends(self):
        domain = ("rail", 0, "", "", False)
        tracks = tuple(shapely.LineString([(18, y), (260, y)]) for y in (-4, 4))
        courses = tuple(
            (
                tuple(
                    RouteNode((int(x * 1000), int(y * 1000)), domain)
                    for x, y in line.coords
                ),
                line,
            )
            for line in tracks
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            surface_rail_courses=courses,
            surface_rail_lines=tracks,
            rail_route=((-15, -4), (240, -4)),
            features=[
                ("building", shapely.box(14, -10, 120, 10), {"render_height": 10}),
                (
                    "transportation",
                    shapely.LineString([(0, -15), (0, 15)]),
                    {"class": "minor"},
                ),
                (
                    "transportation",
                    shapely.box(24, -2, 138, 2),
                    {"class": "path", "subclass": "platform"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-15, y), (16, y), (18, y)]),
                        {"class": "rail", "brunnel": "bridge"},
                    )
                    for y in (-4, 4)
                ),
                *(("transportation", line, {"class": "rail"}) for line in tracks),
            ],
        )
        world = assemble(source, 265)
        check_rail_heads(world, shapely.LineString(source.rail_route))
        bed = world["rail ballast"]
        for y in (-4, 4):
            before, after = (
                support_height(bed, (x, y)).max() for x in (17.9999, 18.0001)
            )
            self.assertAlmostEqual(before, after, places=5)
            self.assertGreater(after, support_height(bed, (220, y)).max())

    def test_station_opens_rail_level_and_preserves_the_storey_below(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                ("building", shapely.box(14, -8, 65, 8), {"render_height": 12}),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "minor"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-15, y), (17, y)]),
                        {"class": "rail", "brunnel": "bridge"},
                    )
                    for y in (-3, 3)
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(17, y), (72, y)]),
                        {"class": "rail"},
                    )
                    for y in (-3, 3)
                ),
                (
                    "transportation",
                    shapely.box(20, -1, 55, 1),
                    {"class": "path", "subclass": "platform"},
                ),
            ],
        )
        meshes = assemble(source, 80)
        bed = meshes["rail ballast"]
        z = support_height(bed, (30, -3)).max()
        self.assertAlmostEqual(support_height(bed, (13.99, -3)).max(), z)
        self.assertAlmostEqual(support_height(bed, (14.01, -3)).max(), z)
        self.assertGreater(support_height(meshes["rail head"], (30, -2.25)).max(), z)
        sections = []
        for vertices, faces in meshes.values():
            triangles = np.asarray(vertices)[faces]
            front = triangles[(abs(triangles[:, :, 0] - 14) < 0.3).all(axis=1)]
            sections.extend(shapely.polygons(front[:, :, 1:]))
        section = shapely.union_all([panel for panel in sections if panel.area > 1e-8])
        self.assertFalse(section.covers(shapely.Point(-3, z + 1)))
        self.assertTrue(section.covers(shapely.Point(0, z + 1)))
        self.assertTrue(section.covers(shapely.Point(-3, 1.0)))
        self.assertTrue(section.covers(shapely.Point(-3, z + 4.7)))

        # A platform continuing beyond the shed establishes the surface corridor.
        # The same rails must not also be emitted through the ceiling.
        name, _, tags = source.features[-1]
        source.features[-1] = (name, shapely.box(20, -1, 72, 1), tags)
        through = assemble(source, 80)
        for y in (-3, 3):
            levels = support_height(through["rail ballast"], (30, y))
            self.assertAlmostEqual(levels.min(), BALLAST_DEPTH)
            self.assertAlmostEqual(levels.max(), BALLAST_DEPTH)
            for side in (-1, 1):
                point = (30, y + side * RAIL_HEAD_SPACING_M / 2)
                top = support_height(through["rail head"], point).max()
                self.assertAlmostEqual(top, BALLAST_DEPTH + RAIL_TOP_ABOVE_BED)

        source.features.pop()
        closed = assemble(source, 80)
        self.assertEqual(support_height(closed["rail ballast"], (30, -3)).size, 0)

    def test_ground_station_preserves_both_tracks_through_the_building(self):
        outline = shapely.box(-22.0000003, -9, 22.0000003, 9)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", outline, {"render_height": 12}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-45, y), (45, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-3, 3)
                ),
                (
                    "transportation",
                    shapely.box(-22, -0.7, 22, 0.7),
                    {"class": "path", "subclass": "platform"},
                ),
            ],
        )
        world = assemble(source, 50)
        (platform,) = world.architecture.surface_platforms
        self.assertTrue(platform.footprint.covers(shapely.Point(0, 0)))
        self.assertAlmostEqual(
            support_height(world["paving"], (0, 0)).max()
            - support_height(world["rail head"], (0, 3.75)).max(),
            0.8,
        )
        for x in np.linspace(-28, 28, 57):
            for y in (-3, 3):
                self.assertAlmostEqual(
                    support_height(world["rail ballast"], (x, y)).max(), 0.18
                )
                head = support_height(world["rail head"], (x, y + 0.75)).max()
                if abs(x) < 22:
                    self.assertGreaterEqual(
                        support_height(world["bridge deck"], (x, y)).max() - head, 5.4
                    )
        sections = []
        for material, (vertices, faces) in world.items():
            triangles = np.asarray(vertices)[faces]
            # Include the recessed pane in the elevation above the track portal.
            base = material.partition(" #")[0]
            depth = 0.25 if base in ("glass", "window glazing") else 1e-5
            front = triangles[(abs(triangles[:, :, 0] - 22) < depth).all(axis=1)]
            sections.extend(shapely.polygons(front[:, :, 1:]))
        facade = shapely.union_all([panel for panel in sections if panel.area > 1e-8])
        self.assertFalse(facade.covers(shapely.Point(3, 1)))
        self.assertTrue(facade.covers(shapely.Point(3, 6.5)))
        self.assertTrue(facade.covers(shapely.Point(3, 8)))
        self.assertTrue(facade.covers(shapely.Point(8, 1)))

        source.height = lambda xy: 4.0 * np.exp(-0.5 * ((xy[:, 0] - 45.0) / 2.0) ** 2)
        graded = assemble(source, 50)
        x = np.linspace(-40, 40, 81)
        z = np.array(
            [
                support_height(graded["rail ballast"], (station, 3)).max()
                for station in x
            ]
        )
        self.assertLessEqual(np.max(abs(np.diff(z))), 0.030001)

        source.features.pop()
        closed = assemble(source, 50)
        self.assertFalse(closed.architecture.surface_platforms)
        self.assertEqual(support_height(closed["rail ballast"], (0, 3)).size, 0)

    def test_platform_path_identifies_a_train_shed_across_the_view_boundary(self):
        path = {"class": "path", "subclass": "platform"}
        tracks = [
            (
                "transportation",
                shapely.LineString([(-90, y), (90, y)]),
                {"class": "rail", "subclass": "rail"},
            )
            for y in (-3, 3)
        ]
        shed = ("building", shapely.box(-65, -9, 15, 9), {"render_height": 4})
        platform = shapely.LineString([(-75, 0), (25, 0)])

        def station(rails, line, tags):
            return assemble(
                SimpleNamespace(
                    height=lambda xy: np.zeros(len(xy)),
                    features=[shed, *rails, ("transportation", line, tags)],
                ),
                50,
            )

        world = station(tracks, platform, path)
        for y in (-3, 3):
            for x in np.linspace(-40, 35, 76):
                head = support_height(world["rail head"], (x, y + 0.75)).max()
                if x < 15:
                    ceiling = support_height(world["bridge deck"], (x, y)).max()
                    self.assertGreaterEqual(ceiling - head, 5.4)
        crossing = shapely.LineString([(0, -15), (0, 15)])
        for rails, line, tags in (
            (tracks[:1], platform, path),
            (tracks, crossing, path),
            (tracks, platform, path | {"layer": -1, "brunnel": "tunnel"}),
        ):
            closed = station(rails, line, tags)
            self.assertEqual(support_height(closed["rail ballast"], (0, -3)).size, 0)

    def test_station_rail_clearance_precedes_local_terrain_steps(self):
        rail = {"class": "rail", "subclass": "rail"}
        platform = {"class": "path", "subclass": "platform"}
        steps = {"class": "path", "subclass": "steps", "surface": "paved"}
        source = SimpleNamespace(
            height=lambda xy: 0.12 * xy[:, 1],
            features=[
                ("building", shapely.box(-25, -10, 25, 10), {"render_height": 8}),
                *(
                    ("transportation", shapely.LineString([(-50, y), (50, y)]), rail)
                    for y in (-4, 4)
                ),
                ("transportation", shapely.LineString([(-40, 0), (40, 0)]), platform),
                ("transportation", shapely.LineString([(0, 0), (0, 3)]), steps),
                ("transportation", shapely.LineString([(35, 12), (35, 15)]), steps),
            ],
        )
        world = assemble(source, 55)
        for x in np.linspace(-30, 30, 61):
            for y in (-4, 4):
                self.assertTrue(support_height(world["rail head"], (x, y + 0.75)).size)
        self.assertFalse(support_height(world["paving"], (0, 2.5)).size)
        for y in (12.1, 12.2):
            self.assertAlmostEqual(support_height(world["paving"], (35, y)).max(), 1.44)

    def test_connected_station_parts_share_only_their_through_tracks(self):
        rail = {"class": "rail", "subclass": "rail"}
        platform = {"class": "path", "subclass": "platform"}
        features = [
            *(
                ("transportation", shapely.LineString([(-55, y), (55, y)]), rail)
                for y in (-3, 3)
            ),
            *(
                ("transportation", shapely.LineString([(a, 0), (b, 0)]), platform)
                for a, b in ((-35, -10), (10, 35))
            ),
            ("building", shapely.box(-35, -9, -10, 9), {"render_height": 5}),
            ("building", shapely.box(10, -9, 35, 9), {"render_height": 5}),
            ("building", shapely.box(30, -12, 43, 12), {"render_height": 20}),
            (
                "building",
                shapely.box(-10, -9, 10, 9),
                {"render_height": 15, "render_min_height": 10},
            ),
            (
                "transportation",
                shapely.LineString([(0, -12), (0, 12)]),
                {"class": "path", "subclass": "footway", "ramp": 1},
            ),
        ]
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=features)
        world = assemble(source, 60)
        for y in (-3, 3):
            for x in np.linspace(-48, 48, 97):
                head = support_height(world["rail head"], (x, y + 0.75)).max()
                if 36 <= x <= 42:
                    ceiling = support_height(world["bridge deck"], (x, y)).max()
                    self.assertGreaterEqual(ceiling - head, 5.4)
        features.pop(4)
        closed = assemble(source, 60)
        self.assertEqual(support_height(closed["rail ballast"], (0, 3)).size, 0)

    def test_mapped_station_cover_joins_parallel_rail_leads(self):
        rail = {"class": "rail", "subclass": "rail"}
        platform = shapely.box(-30, -1.85, 30, 1.85)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", shapely.box(-15, -9, 15, 9), {"render_height": 5}),
                *(
                    ("transportation", shapely.LineString([(a, y), (b, y)]), tags)
                    for y in (-3, 3)
                    for a, b, tags in (
                        (-45, -18, rail),
                        (-18, 18, rail | {"brunnel": "tunnel", "layer": -1}),
                        (18, 45, rail),
                    )
                ),
                ("transportation", platform, {"class": "path", "subclass": "platform"}),
            ],
        )
        world = assemble(source, 50)
        for y in (-3, 3):
            for x in np.linspace(-25.0, 25.0, 51):
                head = support_height(world["rail head"], (x, y + 0.75)).max()
                self.assertAlmostEqual(head, 0.532)
                if abs(x) < 15.0:
                    ceiling = support_height(world["bridge deck"], (x, y)).max()
                    self.assertGreaterEqual(ceiling - head, 5.4)
        (raised,) = world.architecture.surface_platforms
        self.assertTrue(raised.boarding_edges)
        for x in np.linspace(-24, 24, 193):
            self.assertAlmostEqual(support_height(world["paving"], (x, 0)).max(), 1.332)

        source.features.pop()
        unproven = assemble(source, 50)
        self.assertEqual(support_height(unproven["rail ballast"], (0, 3)).size, 0)

    def test_short_cross_track_building_keeps_station_tracks_and_end_supports(self):
        outline = shapely.box(-2, -7, 2, 7)
        rails = tuple(
            (
                "transportation",
                shapely.LineString([(-32, y), (32, y)]),
                {"class": "rail", "subclass": "rail"},
            )
            for y in (-1.9, 1.9)
        )
        platform = (
            "transportation",
            shapely.box(8, -0.55, 24, 0.55),
            {"class": "path", "subclass": "platform", "layer": 1},
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[("building", outline, {"render_height": 5}), *rails, platform],
        )
        world = assemble(source, 40)
        deck = indexed_surface_elevations(world["bridge deck"])
        heads = indexed_surface_elevations(world["rail head"])
        for y in (-1.9, 1.9):
            x = np.linspace(-8, 8, 81)
            z = heads(np.c_[x, np.full(len(x), y + 0.75)])
            self.assertTrue(np.isfinite(z).all())
            crossing = abs(x) < 2
            soffit = deck(np.c_[x[crossing], np.full(crossing.sum(), y)])
            self.assertGreaterEqual(np.min(soffit - z[crossing]), 5.4)
        edge = []
        for vertices, faces in world.values():
            triangles = np.asarray(vertices)[faces]
            front = triangles[(abs(triangles[:, :, 0] - 2) < 1e-6).all(axis=1)]
            edge.extend(shapely.polygons(front[:, :, 1:]))
        facade = shapely.union_all([panel for panel in edge if panel.area > 1e-8])
        for y in (-6, 6):
            self.assertTrue(facade.covers(shapely.Point(y, 1)))
        source.features.pop()
        closed = assemble(source, 40)
        self.assertEqual(support_height(closed["rail head"], (0, 2.65)).size, 0)

    def test_recovered_bed_clears_car_overhang_across_skew_deck_joint(self):
        axes = (
            shapely.LineString([(-70, 0), (0, 0)]),
            shapely.LineString([(-50, 5), (0, -5)]),
        )
        spans = (
            shapely.LineString([(0, 0), (30, 5)]),
            shapely.LineString([(0, -5), (30, -11)]),
        )
        deck = SimpleNamespace(
            tracks=spans,
            mode="rail",
            footprint=shapely.box(0, -14, 30, 7),
            height=lambda point: 1.0,
        )
        nodes = tuple(RouteNode((i, 0), ("rail", 0, "", "", False)) for i in range(2))
        beds = plan_surface_rail(
            tuple(("transportation", axis, {"class": "rail"}) for axis in axes),
            shapely.box(-80, -25, 50, 25),
            lambda xy: np.zeros(len(xy)),
            decks=(deck,),
            routes=axes,
            courses=tuple((nodes, axis) for axis in axes),
            blocked=(),
        )
        main, neighbour = (
            next(b for b, _ in beds if b.footprint.covers(shapely.Point(-1, y)))
            for y in (0, -5)
        )
        path = shapely.line_merge(
            shapely.MultiLineString([shapely.LineString(main.centreline), spans[0]])
        )
        for direction in (path, path.reverse()):
            cars = car_footprints(
                direction, length=20, width=2.8, pivot_spacing=14, step=0.1
            )
            self.assertGreaterEqual(
                shapely.distance(cars, neighbour.footprint).min(), CAR_MARGIN_M
            )

    def test_direct_and_station_approaches_match_both_heads_at_skew_deck_end(self):
        span = shapely.LineString([(-40, 0), (0, 0)])
        land = shapely.LineString([(0, 0), (180, 30)])
        deck = SimpleNamespace(
            tracks=(span,),
            mode="rail",
            footprint=shapely.box(-40, -2, 0, 2),
            height=lambda point: 3.5,
        )
        nodes = tuple(RouteNode((i, 0), ("rail", 0, "", "", False)) for i in range(2))
        for reverse, platform in (
            (False, None),
            (True, None),
            (False, shapely.box(140, 30, 180, 37)),
            (True, shapely.box(140, 30, 180, 37)),
        ):
            route = land.reverse() if reverse else land
            [(formation, products)] = plan_surface_rail(
                (("transportation", land, {"class": "rail"}),),
                shapely.box(-50, -40, 200, 40),
                lambda xy: np.zeros(len(xy)),
                blocked=(),
                decks=(deck,),
                routes=(route,),
                courses=((nodes, route),),
                platforms=platform,
            )
            heads = indexed_surface_elevations(
                next((v, f) for material, v, f in products if material == "rail head")
            )
            np.testing.assert_allclose(
                heads([[0.02, side * RAIL_HEAD_SPACING_M / 2] for side in (-1, 1)]),
                3.5 + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                atol=1e-5,
            )
            xy = formation.centreline
            z = formation.heights(xy)
            grade = np.diff(z) / np.linalg.norm(np.diff(xy, axis=0), axis=1)
            self.assertLessEqual(abs(grade).max(), MAXIMUM_RAIL_GRADE + 1e-6)
            self.assertAlmostEqual(z[0 if reverse else -1], BALLAST_DEPTH, places=5)

    def test_expanding_the_window_to_a_deck_preserves_the_tunnel_lead(self):
        mapped = shapely.LineString([(-100, 0), (0, 0)])
        approach = shapely.LineString([(-70, 0), (0, 0)])
        span = shapely.LineString([(-140, 0), (-100, 0)])
        deck = SimpleNamespace(tracks=(span,), footprint=shapely.box(-140, -2, -95, 2))
        features = (("transportation", mapped, {"class": "rail"}),)
        extent = shapely.box(-150, -10, 10, 10)
        leads = shapely.STRtree([approach.reverse()])
        [local] = surface_rail_axes(
            features, extent, (), (approach,), tunnel_leads=leads
        )
        [expanded] = surface_rail_axes(
            features, extent, (deck,), (approach,), tunnel_leads=leads
        )
        self.assertTrue(expanded.equals(local))
        [full] = surface_rail_axes(
            features, extent, (deck,), (mapped,), tunnel_leads=leads
        )
        self.assertTrue(full.disjoint(deck.footprint))
        self.assertTrue(full.covers(approach))
        direct = shapely.STRtree([mapped.reverse()])
        reserved = surface_rail_axes(
            features, extent, (deck,), (mapped,), tunnel_leads=direct
        )
        self.assertTrue(all(line.is_empty for line in reserved))
        crossing = shapely.STRtree([shapely.LineString([(-20, -5), (-20, 5)])])
        unrelated = surface_rail_axes(
            features, extent, (deck,), (mapped,), tunnel_leads=crossing
        )
        self.assertTrue(all(line.is_empty for line in unrelated))

    def test_remote_deck_does_not_consume_platform_track(self):
        land = shapely.LineString([(0, 0), (100, 0)])
        span = shapely.LineString([(-25, 0), (0, 0)])
        extent = shapely.box(-30, -12, 110, 12)
        features = (("transportation", land, {"class": "rail"}),)
        deck = SimpleNamespace(tracks=(span,), footprint=shapely.box(-25, -2, 6, 2))
        island = shapely.box(40, 2, 90, 7)
        [track] = surface_rail_axes(
            features, extent, (deck,), (land,), platforms=island
        )
        self.assertFalse(track.intersects(deck.footprint))
        self.assertTrue(track.covers(shapely.LineString([(40, 0), (100, 0)])))

    def test_mapped_ground_axis_reaches_a_verified_cover_beyond_the_deck(self):
        land = shapely.LineString([(0, 0), (30, 0)])
        deck_axis = shapely.LineString([(-15, 0), (0, 0)])
        features = (("transportation", land, {"class": "rail"}),)
        extent = shapely.box(-20, -20, 40, 20)
        deck = SimpleNamespace(
            tracks=(deck_axis,), footprint=shapely.box(-15, -2, 0, 2)
        )
        opening = shapely.box(12, -2.2, 16, 2.2)
        cover = StationHall(opening, opening, 0, 6, roof=opening)
        self.assertTrue(
            all(
                axis.is_empty
                for axis in surface_rail_axes(features, extent, (deck,), (land,))
            )
        )
        self.assertEqual(
            surface_rail_axes(features, extent, (deck,), (land,), overpasses=(cover,)),
            (land,),
        )
        deck.footprint = shapely.box(-15, -2, 3, 2)
        [surviving] = surface_rail_axes(
            features, extent, (deck,), (land,), overpasses=(cover,)
        )
        self.assertFalse(surviving.intersects(deck.footprint))
        self.assertEqual(surviving.coords[-1], land.coords[-1])
        self.assertAlmostEqual(surviving.length, 27, places=3)

    def test_platform_annex_moves_only_its_unattributed_trackside_wall(self):
        annex = shapely.box(0, 1.3, 3, 4)
        platform = shapely.box(-20, 1.3, 0, 4)
        axis = shapely.LineString([(-25, 0), (25, 0)])
        plan = PlatformCanopy(platform, platform, 5, axis.buffer(2.2), 1)
        tags = {"render_height": 5, "render_min_height": 0}
        [(fitted, _)] = fit_platform_annexes((), ((annex, tags),), (plan,), (axis,))
        self.assertAlmostEqual(fitted.distance(axis), 2.2)
        self.assertEqual(fitted.bounds[2:], annex.bounds[2:])
        explicit = tags | {"building": "station"}
        self.assertEqual(
            fit_platform_annexes((), ((annex, explicit),), (plan,), (axis,)),
            ((annex, explicit),),
        )

    def test_joined_platform_outline_does_not_pave_a_path_over_the_rails(self):
        island = shapely.box(-60, -1.25, 60, 1.25)
        tags = {"class": "path", "subclass": "platform", "id": 12}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", island, tags),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-70, y), (70, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-3, 3)
                ),
            ],
            ground_tile_joins=[(shapely.LineString(island.exterior), tags)],
        )
        world = assemble(source, 48)
        (platform,) = world.architecture.surface_platforms
        for y in (-3, 3):
            for x in (-45, 0, 45):
                self.assertTrue(support_height(world["rail ballast"], (x, y)).size)
            self.assertTrue(
                any(
                    edge.distance(shapely.Point(0, y)) < 2
                    for edge in platform.boarding_edges
                )
            )

    def test_open_air_platform_keeps_its_crop_edges_open(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-70, 3), (70, 3)]),
                    {"class": "rail", "subclass": "rail"},
                ),
                (
                    "transportation",
                    shapely.box(-60, -1.25, 60, 1.25),
                    {"class": "path", "subclass": "platform"},
                ),
            ],
        )
        world = assemble(source, 48)
        (platform,) = world.architecture.surface_platforms
        for x in (-45.0, 0.0, 45.0):
            self.assertAlmostEqual(support_height(world["paving"], (x, 0)).max(), 1.332)
        self.assertGreater(sum(edge.length for edge in platform.boarding_edges), 80.0)
        self.assertTrue(
            platform.retaining_edge.intersection(
                shapely.box(-48, -48, 48, 48).boundary
            ).is_empty
        )

    def test_oblique_station_portals_leave_the_walkway_open(self):
        def station_axis(shape):
            return rotate(shape, 29, origin=(0, 0))

        outline = station_axis(shapely.box(-20, -10, 20, 10))
        route = station_axis(shapely.LineString([(-21, 0), (21, 0)]))
        opening = outline.intersection(route.buffer(2), grid_size=1e-6)
        hall = StationHall(opening, opening, 0, 6, roof=opening)
        self.assertTrue(hall.solid_below(outline).disjoint(route.buffer(0.6)))

    def test_station_shares_ballast_across_grade_corrected_tracks(self):
        centres = (-1.5, 1.5)
        source = SimpleNamespace(
            height=lambda xy: 4.0 * np.exp(-0.5 * ((xy[:, 0] - 45.0) / 2.0) ** 2),
            features=[
                ("building", shapely.box(-22, -7, 22, 7), {"render_height": 12}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-45, y), (45, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in centres
                ),
                *(
                    (
                        "transportation",
                        shapely.box(-21, lower, 21, upper),
                        {"class": "path", "subclass": "platform"},
                    )
                    for lower, upper in ((-5.5, -3.5), (3.5, 5.5))
                ),
            ],
        )
        world = assemble(source, 50)
        for centre in centres:
            for station in np.linspace(-30, 30, 61):
                for head in (-0.75, 0.75):
                    self.assertTrue(
                        support_height(
                            world["rail head"], (station, centre + head)
                        ).size
                    )
        self.assertTrue(support_height(world["rail ballast"], (0, 0)).size)

    def test_side_shelter_spans_stair_bays_without_posts_in_the_opening(self):
        roof = shapely.box(-24, 2, 24, 10)
        gap = shapely.box(-7, 5, 7, 11)
        platform = shapely.box(-36, 1.72, 36, 10).difference(gap)
        features = [
            ("transportation", platform, {"class": "path", "subclass": "platform"}),
            (
                "transportation",
                shapely.LineString([(-48, 0), (48, 0)]),
                {"class": "rail", "subclass": "rail"},
            ),
        ]
        walk = shapely.MultiLineString([[(-32, 4), (32, 4)], [(0, 4), (0, 6)]])
        path = ("transportation", walk, {"class": "path", "subclass": "footway"})
        flight = shapely.LineString([(-6, 7), (6, 7)])
        steps = (
            "transportation",
            flight,
            {"class": "path", "subclass": "steps", "level": -1},
        )
        buildings = [(roof, {"render_height": 5})]
        self.assertFalse(platform_canopies([*features, path], buildings))
        self.assertFalse(platform_canopies([*features, steps], buildings))
        short = ("transportation", shapely.LineString([(-20, 4), (10, 4)]), path[2])
        self.assertFalse(platform_canopies([*features, short, steps], buildings))
        private = ("transportation", walk, dict(path[2], access="private"))
        self.assertFalse(platform_canopies([*features, private, steps], buildings))
        elsewhere = ("transportation", shapely.LineString([(9, 7), (20, 7)]), steps[2])
        self.assertFalse(platform_canopies([*features, path, elsewhere], buildings))
        source = SimpleNamespace(
            height=lambda xy: 0.015 * xy[:, 0],
            features=[*features, path, steps, ("building", roof, buildings[0][1])],
        )
        world = assemble(source, 48)
        [fitted] = world.architecture.surface_platforms
        xy = np.array([(x, y) for x in np.arange(-32, 32, 0.25) for y in (3.2, 4, 4.8)])
        np.testing.assert_allclose(
            indexed_surface_elevations(world["paving"])(xy),
            fitted.heights(xy),
            atol=1e-5,
        )
        self.assertFalse(fitted.footprint.contains(shapely.Point(0, 7)))
        for x in (-18, 0, 18):
            self.assertTrue(support_height(world["roof"], (x, 7)).size)
        steel = np.asarray(world["painted iron"][0])
        feet = steel[steel[:, 2] < fitted.heights(steel[:, :2]) + 0.1]
        self.assertGreater(len(feet), 0)
        self.assertTrue(shapely.contains_xy(fitted.footprint, feet[:, :2]).all())
        self.assertTrue(
            shapely.disjoint(
                shapely.points(feet[:, :2]), walk.buffer(0.9).union(flight.buffer(0.9))
            ).all()
        )

        # No floating roof if the available deck cannot carry the frames.
        plan = platform_canopies([*features, path, steps], buildings)[roof]
        blocked = replace(plan, side_walks=roof)
        meshes = MeshBuffers()
        draw_side_platform_shelters(meshes, (blocked,), (fitted,))
        self.assertFalse(meshes)

    def test_side_platform_shelter_preserves_the_walk_and_seats_its_frames(self):
        covers = [shapely.box(-24, 2, 8, 10), shapely.box(-8, 2, 24, 10)]
        path = shapely.LineString([(-35, 4), (35, 4)])
        features = [
            (
                "transportation",
                shapely.box(-36, 1.72, 36, 10),
                {"class": "path", "subclass": "platform"},
            ),
            (
                "transportation",
                shapely.LineString([(-48, 0), (48, 0)]),
                {"class": "rail", "subclass": "rail"},
            ),
        ]
        tags = {"class": "path", "subclass": "footway"}
        buildings = [(roof, {"render_height": 5}) for roof in covers]
        for changes in (
            {"layer": 1},
            {"access": "private"},
            {"subclass": "steps"},
            {"indoor": "yes"},
        ):
            self.assertFalse(
                platform_canopies(
                    [*features, ("transportation", path, tags | changes)], buildings
                )
            )
        features.append(("transportation", path, tags))
        self.assertFalse(
            platform_canopies(
                features, [(covers[0], {"render_height": 5, "building": "retail"})]
            )
        )
        world = assemble(
            SimpleNamespace(
                height=lambda xy: 0.02 * xy[:, 0],
                features=[
                    *features,
                    *(("building", roof, props) for roof, props in buildings),
                ],
            ),
            48,
        )
        [platform] = world.architecture.surface_platforms
        xy = np.array([(x, y) for x in np.arange(-32, 32, 0.25) for y in (3.2, 4, 4.8)])
        np.testing.assert_allclose(
            indexed_surface_elevations(world["paving"])(xy),
            platform.heights(xy),
            atol=1e-5,
        )
        for x in (-22, -2, 22):
            levels = np.unique(support_height(world["roof"], (x, 4)))
            self.assertEqual(len(levels), 2)
            self.assertGreater(
                levels.min() - platform.heights(np.array([[x, 4]]))[0], 4
            )
        vertices = np.asarray(world["painted iron"][0])
        heights = vertices[:, 2] - platform.heights(vertices[:, :2])
        feet = vertices[heights < 0.1]
        self.assertGreater(len(feet), 0)
        self.assertGreater(np.min(heights), -0.1)
        self.assertLessEqual(heights[heights < 0.1].max(), 0.0)
        self.assertTrue(np.all(abs(feet[:, 1] - 4) > 0.9))
        self.assertFalse(support_height(world["roof"], (0, 1)).size)

        cropped = replace(
            platform,
            footprint=platform.footprint.intersection(shapely.box(-16, 0, 24, 12)),
        )
        meshes = MeshBuffers()
        plans = platform_canopies(features, buildings[::-1])
        draw_side_platform_shelters(meshes, tuple(plans.values()), (cropped,))
        points = np.asarray(meshes["painted iron"][0])
        bottoms = points[points[:, 2] < cropped.heights(points[:, :2]) + 0.1]
        np.testing.assert_allclose(
            np.unique(bottoms[:, :2], axis=0),
            np.unique(feet[feet[:, 0] > -16, :2], axis=0),
            atol=1e-6,
        )

    def test_canopy_keeps_the_terminal_clear_of_the_platform_end_walk(self):
        roof = shapely.box(-20, -4, 20, 4)
        platform = shapely.box(-15, -3, 20, 3)
        features = [
            ("transportation", platform, {"class": "path", "subclass": "platform"}),
            *(
                (
                    "transportation",
                    shapely.LineString([(-16, y), (40, y)]),
                    {"class": "rail"},
                )
                for y in (-4, 4)
            ),
        ]
        space = platform_canopies(features, [(roof, {"render_height": 5})])[
            roof
        ].rail_space
        for y in (-4, 4):
            self.assertTrue(
                space.covers(shapely.Point(-16, y).buffer(BALLAST_WIDTH / 2))
            )
        self.assertTrue(space.disjoint(shapely.LineString([(-19, -6), (-19, 6)])))

    def test_omitting_platform_canopies_preserves_tracks_and_small_buildings(self):
        low = {"render_height": 5}
        roof = shapely.box(-16, -5, 16, 5)
        alias = shapely.box(-16, -5, -3, 5)
        kiosk = shapely.box(2, -1, 6, 1)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                *(("building", outline, low) for outline in (roof, alias, kiosk)),
                (
                    "transportation",
                    shapely.box(-17, -3.7, 17, 3.7),
                    {"class": "path", "subclass": "platform"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-40, y), (40, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-4.4, 4.4)
                ),
            ],
        )
        world = assemble(source, 48)
        for station in np.linspace(-18, 18, 37):
            for head in (-3.65, 3.65):
                self.assertTrue(
                    support_height(world["rail head"], (station, head)).size
                )
        self.assert_open_boarding(world)
        self.assertTrue(support_height(world["roof"], (4, 0)).size)
        self.assertFalse(support_height(world["roof"], (-9, 0)).size)

    def test_omitting_a_layered_canopy_preserves_boarding_on_surface_tracks(self):
        roof = shapely.box(-16, -5, 16, 5)
        platform = shapely.box(-17, -3.0, 17, 3.0)
        buildings = [(roof, {"render_height": 5})]
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", *buildings[0]),
                (
                    "transportation",
                    platform,
                    {"class": "path", "subclass": "platform", "layer": 1},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-40, y), (40, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-4.9, 4.9)
                ),
            ],
        )
        world = assemble(source, 48)
        (boarding,) = world.architecture.surface_platforms
        self.assertTrue(boarding.boarding_edges)
        self.assertTrue(boarding.footprint.covers(platform))
        for y in (-4.9, 4.9):
            axis = shapely.LineString([(-40, y), (40, y)])
            self.assertAlmostEqual(boarding.footprint.distance(axis), BALLAST_WIDTH / 2)
        for station in (-13.0, 2.0, 13.0):
            for y in (-4.9, 4.9):
                head = y - np.sign(y) * RAIL_HEAD_SPACING_M / 2
                self.assertTrue(
                    support_height(world["rail head"], (station, head)).size
                )
        self.assert_open_boarding(world)
        elevated = (
            "transportation",
            shapely.LineString([(-40, 4.9), (40, 4.9)]),
            {"class": "rail", "subclass": "rail", "brunnel": "bridge", "layer": 1},
        )
        self.assertFalse(platform_canopies([*source.features, elevated], buildings))

    def test_split_platform_canopy_joins_only_compatible_boarding_surfaces(self):
        roof = shapely.box(-16, -5, 16, 5)
        lower = shapely.box(-17, -3.7, 17, 0)
        upper = shapely.box(-17, 0, 17, 3.7)
        buildings = [(roof, {"render_height": 5})]
        rail = {"class": "rail", "subclass": "rail"}
        platform = {"class": "path", "subclass": "platform"}
        sources = [
            ("transportation", shapely.LineString([(-40, y), (40, y)]), rail)
            for y in (-4.4, 4.4)
        ]
        first = ("transportation", lower, platform)
        second = ("transportation", upper, platform | {"layer": 1})
        self.assertFalse(platform_canopies([*sources, first], buildings))
        self.assertFalse(platform_canopies([*sources, first, first], buildings))
        for pair in ((first, second), (second, first)):
            recovered = platform_canopies([*sources, *pair], buildings)[roof]
            self.assertTrue(
                recovered.platform.equals(roof.intersection(lower.union(upper)))
            )
        elevated = ("transportation", sources[-1][1], rail | {"layer": 1})
        self.assertFalse(
            platform_canopies([*sources, first, second, elevated], buildings)
        )

        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[("building", *buildings[0]), *sources, first, second],
        )
        world = assemble(source, 48)
        self.assertNotIn("roof", world)
        self.assert_open_boarding(world)
        for y in (-4.4, 4.4):
            head = y - np.sign(y) * RAIL_HEAD_SPACING_M / 2
            self.assertTrue(support_height(world["rail head"], (0, head)).size)

    def assert_open_boarding(self, world):
        (platform,) = world.architecture.surface_platforms
        self.assertTrue(platform.boarding_edges)
        vertices = np.asarray(world["bridge deck"][0])
        self.assertLessEqual(vertices[:, 2].max(), platform.elevation.max() + 1e-6)
