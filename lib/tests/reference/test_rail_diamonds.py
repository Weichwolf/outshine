import unittest
from dataclasses import replace
from math import cos, radians, sin, tan
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.elevated_rail import ElevatedRailDeck
from outshine.architecture.transport.elevated_rail_forks import _rail_head_sampler
from outshine.architecture.transport.rail_approaches import ballast_shoulders
from outshine.architecture.transport.rail_ballast import SPACING_M
from outshine.architecture.transport.rail_deck_crossing import (
    _fit_formation,
    fit_deck_crossing,
)
from outshine.architecture.transport.rail_deck_routes import bridge_track_layout
from outshine.architecture.transport.rail_design import default_rail_design
from outshine.architecture.transport.rail_diamond_geometry import (
    ballast_area,
    crossing_span,
    seat_diamonds_at_turnouts,
)
from outshine.architecture.transport.rail_diamond_seats import seat_ground_diamonds
from outshine.architecture.transport.rail_formation_contacts import retain_rail_tail
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED, RailRecipe
from outshine.architecture.transport.rail_junction_beds import (
    _anchor,
    fit_rail_junction_bed,
)
from outshine.architecture.transport.rail_linked_diamonds import (
    _full_crossing,
    join_linked_diamonds,
)
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.rail_routes import (
    ground_rail_extensions,
    surface_rail_courses,
    surface_rail_lines,
)
from outshine.architecture.transport.rail_switch_hardware import (
    plan_switch_hardware,
    rail_frogs,
    switch_meshes,
)
from outshine.architecture.transport.rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    RailDiamond,
    TrackLayout,
    Turnout,
    common_switch_stem,
    minimum_switch_stem,
    track_layout,
)
from outshine.architecture.transport.route_graph import RouteNode, route_graph
from outshine.architecture.transport.route_tiles import geography
from outshine.architecture.transport.shared_rail import (
    _crop_crossovers,
    _track_fragments_outside_switch,
    fit_anchored_ground_turnouts,
    fit_rail_bed,
    rail_terminal_clearance,
)
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    RAIL_HEAD_SPACING_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble
from shapely.affinity import rotate
from shapely.ops import substring

from lib.tests.fixtures.infrastructure.rail_vehicle import check_rail_heads
from lib.tests.reference.test_pedestrian_tunnels import metric
from lib.tests.reference.test_route_graph import WEST, layer, way


class RailDiamondTest(unittest.TestCase):
    def test_turnout_seating_preserves_area_reservations_across_two_joins(self):
        domain = ("rail", 0, "", "", False)
        courses, routes = [], []
        for east in (-50, 50):
            origin = (east, 0)
            shared = RouteNode(origin, domain)
            layout = [
                (
                    (shared, RouteNode((east + x, y), domain)),
                    shapely.LineString([origin, (east + x, y)]),
                )
                for x, y in ((-35, 0), (35, 0), (35, 4))
            ]
            courses.extend(layout)
            routes.extend(substring(axis, 1, 35) for _, axis in layout[:2])
        formations = plan_surface_rail(
            (),
            shapely.box(-90, -10, 90, 10),
            lambda xy: 0.15 * (xy[:, 0] > 50),
            blocked=(shapely.box(0, 6, 2e-7, 8),),
            routes=tuple(routes),
            courses=tuple(courses),
            graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
        )
        self.assertEqual(len(formations), 6)
        for east in (-50, 50):
            self.assertEqual(
                sum(
                    bed.footprint.covers(shapely.Point(east, 0))
                    for bed, _ in formations
                ),
                1,
            )

        sample = _rail_head_sampler(formations)
        stations = np.linspace(40, 60, 401)
        profiles = []
        for side in (-1, 1):
            offset = np.full_like(stations, side * RAIL_HEAD_SPACING_M / 2)
            heights = sample(np.c_[stations, offset])
            profiles.append(heights)
            self.assertTrue(np.isfinite(heights).all())
            self.assertAlmostEqual(heights[-1] - heights[0], 0.15)
            grade = np.diff(heights) / np.diff(stations)
            self.assertLessEqual(np.max(abs(grade)), MAXIMUM_RAIL_GRADE + 1e-6)

        np.testing.assert_allclose(
            profiles[0],
            profiles[1],
            atol=MAXIMUM_GRADE_CHANGE * SPACING_M * RAIL_HEAD_SPACING_M + 1e-6,
        )

    def test_junction_bed_clips_polygon_blockers_with_line_contacts(self):
        axis = shapely.LineString([(-10, 0), (10, 0)])
        extent = shapely.box(-14, -10, 14, 10)
        height = lambda xy: np.zeros(len(xy))
        formations = plan_surface_rail((), extent, height, blocked=(), routes=(axis,))
        obstacle = shapely.box(-4, 1.55, 4, 2.1)
        blocked = shapely.GeometryCollection(
            (obstacle, shapely.LineString([(-2, 1), (3, 1)]))
        )
        fitted = fit_rail_junction_bed(
            TrackLayout((axis,), ()),
            formations,
            0,
            (0,),
            (),
            extent,
            blocked,
            height,
            (),
            (),
            RailRecipe(),
        )
        ((bed, _),) = fitted[0]
        self.assertAlmostEqual(bed.footprint.area, ballast_area((axis,)).area - 0.8)
        self.assertEqual(bed.footprint.intersection(obstacle).area, 0.0)

    def test_turnout_reaches_only_an_aligned_third_approach(self):
        domain = ("rail", 0, "", "", False)
        shared = RouteNode((0, 0), domain)
        courses = tuple(
            ((shared, RouteNode(end, domain)), shapely.LineString([(0, 0), end]))
            for end in ((-50, 0), (80, 0), (40, 5))
        )
        stock = tuple(substring(axis, 1, axis.length) for _, axis in courses[:2])
        for offset in (0.5, 0.0):
            exit_axis = shapely.LineString([(40, 5 + offset), (80, 10 + offset)])
            beds = plan_surface_rail(
                (),
                shapely.box(-55, -15, 90, 15),
                lambda xy: np.zeros(len(xy)),
                blocked=(),
                routes=(*stock, exit_axis),
                courses=courses,
                graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
            )
            switches = [f for f, _ in beds if f.layout and f.layout.turnouts]
            if offset:
                self.assertEqual(switches, [])
                continue
            (switch,) = switches
            self.assertEqual(len(switch.open_ends), 3)
            for section in switch.open_ends:
                self.assertEqual(sum(section in f.open_ends for f, _ in beds), 2)
            for branch, axis in enumerate(switch.layout.axes):
                hardware = plan_switch_hardware(
                    switch.layout,
                    switch.layout.axes,
                    switch.footprint,
                    required_positions=((0, bool(branch)),),
                )
                self.assertEqual(hardware.positions, (bool(branch),))
                mesh = switch_meshes(
                    hardware, switch.layout, switch.footprint, switch.surface.mesh
                )
                sample = _rail_head_sampler(((switch, mesh),))
                stations = np.linspace(0.05, axis.length - 0.05, 501)
                xy = shapely.get_coordinates(
                    shapely.line_interpolate_point(axis, stations)
                )
                normal = np.gradient(xy, axis=0)[:, ::-1] * [-1, 1]
                normal /= np.linalg.norm(normal, axis=1)[:, None]
                for side in (-1, 1):
                    heights = sample(xy + normal * side * RAIL_HEAD_SPACING_M / 2)
                    np.testing.assert_allclose(
                        heights, BALLAST_DEPTH + RAIL_TOP_ABOVE_BED, atol=1e-6
                    )

    def test_surface_rail_joins_built_approaches_at_a_mapped_turnout(self):
        domain = ("rail", 0, "", "", False)
        shared = RouteNode((0, 0), domain)
        courses = tuple(
            ((shared, RouteNode(end, domain)), shapely.LineString([(0, 0), end]))
            for end in ((-35, 0), (35, 0), (35, 4))
        )
        routes = (substring(courses[0][1], 1, 35), substring(courses[1][1], 1, 35))
        extent = shapely.box(-40, -10, 40, 10)
        graph = SimpleNamespace(rail_paths=(), rail_geometry=None, portals=())

        def ground(xy):
            return 0.01 * xy[:, 0]

        for blocked in ((), (shapely.box(-0.5, -2, 0.5, 2),)):
            with self.subTest(blocked=bool(blocked)):
                formations = plan_surface_rail(
                    (),
                    extent,
                    ground,
                    blocked=blocked,
                    routes=routes,
                    courses=courses,
                    graph=graph,
                )
                centre = np.array([[0.0, 0.0]])
                owners = [
                    bed
                    for bed, _ in formations
                    if bed.footprint.covers(shapely.Point(0, 0))
                ]
                if blocked:
                    self.assertEqual(len(formations), 2)
                    self.assertEqual(owners, [])
                    continue
                (link,) = owners
                self.assertEqual(len(formations), 3)
                self.assertEqual(len(link.open_ends), 2)
                np.testing.assert_allclose(
                    link.surface.partition_heights(centre), BALLAST_DEPTH
                )
                for seam in link.open_ends:
                    self.assertEqual(
                        sum(seam in bed.open_ends for bed, _ in formations), 2
                    )
                    xy = shapely.get_coordinates(shapely.segmentize(seam, 0.2))
                    np.testing.assert_allclose(
                        link.surface.partition_heights(xy),
                        ground(xy) + BALLAST_DEPTH,
                        atol=3e-7,
                    )

    def test_surface_rail_keeps_a_bend_between_regular_profile_stations(self):
        bend = 12.3
        angle = radians(16)
        tail = 28 - bend
        axis = shapely.LineString(
            [(0, 0), (bend, 0), (bend + tail * cos(angle), tail * sin(angle))]
        )
        [(formation, products)] = plan_surface_rail(
            (),
            shapely.box(-4, -5, 34, 12),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=(axis,),
        )
        stations = shapely.get_coordinates(
            shapely.line_interpolate_point(axis, np.linspace(0, 28, 115))
        )
        heights = formation.surface.partition_heights(stations)
        np.testing.assert_allclose(heights, BALLAST_DEPTH)
        self.assertEqual(
            {name for name, _, _ in products}, {"rail head", "rail sleeper"}
        )

    def test_crop_retains_one_axis_from_a_numerically_split_switch_stem(self):
        main = shapely.LineString([(0, 0), (20, 0), (70, 0)])
        branch = shapely.LineString([(0, 0), (20, 1e-8), (70, 5)])
        turnout = Turnout((0, 1, 2), main, branch)
        crop = shapely.box(5, -5, 15, 5)
        (stem,) = _track_fragments_outside_switch(turnout, crop)
        self.assertTrue(stem.equals(shapely.LineString([(5, 0), (15, 0)])))
        self.assertFalse(
            _track_fragments_outside_switch(turnout, shapely.box(5, -5, 21, 5))
        )

    def test_short_diamond_arm_borrows_only_from_the_shared_switch_stem(self):
        stock = shapely.LineString([(-32, 0), (32, 0)])
        short = shapely.LineString([(-22, -22 / 12), (9, 9 / 12)])
        main = shapely.LineString([(9, 0.75), (22, 22 / 12), (35, 35 / 12)])
        branch = shapely.LineString([(9, 0.75), (22, 22 / 12), (38, 5)])
        switch = Turnout((3, 4, 5), main, branch)
        recipe = RailRecipe()
        terminal = short.coords[-1]
        fixed = stock.coords[0]
        head_centre = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
        for arm, end in ((short, -1), (short.reverse(), 0)):
            with self.subTest(end=end):
                diamond = RailDiamond(frozenset(range(4)), (stock, arm))
                layout = TrackLayout((), (switch,), (diamond,))
                self.assertIsNone(crossing_span(stock, arm, recipe))
                self.assertEqual(
                    seat_diamonds_at_turnouts(layout, recipe, fixed_terminal=terminal),
                    layout,
                )
                too_short = replace(
                    switch, branch=shapely.LineString([terminal, (12, 1), (38, 5)])
                )
                unsupported = replace(layout, turnouts=(too_short,))
                self.assertEqual(
                    seat_diamonds_at_turnouts(
                        unsupported, recipe, fixed_terminal=fixed
                    ),
                    unsupported,
                )

                fitted = seat_diamonds_at_turnouts(layout, recipe, fixed_terminal=fixed)
                (crossing,) = fitted.diamonds
                (turnout,) = fitted.turnouts
                seam = crossing.axes[1].coords[end]
                self.assertEqual(seam, turnout.main.coords[0])
                self.assertEqual(seam, turnout.branch.coords[0])
                self.assertEqual(turnout.main.coords[-1], main.coords[-1])
                self.assertEqual(turnout.branch.coords[-1], branch.coords[-1])
                self.assertGreaterEqual(
                    common_switch_stem(turnout.main, turnout.branch),
                    minimum_switch_stem(recipe),
                )
                self.assertEqual(rail_frogs(crossing.axes, head_centre).size, 4)
                self.assertIsNotNone(
                    plan_switch_hardware(fitted, fitted.axes, ballast_area(fitted.axes))
                )

    def test_anchored_approach_fits_a_diamond_and_its_turnouts_together(self):
        points = (
            (-70, 0),
            (-50, 0),
            (0, 0),
            (40, 0),
            (-22, -22 / 12),
            (26, 26 / 12),
            (55, 55 / 12),
            (60, 9),
            (-12, -8),
            (25, -2),
            (38, -2),
        )
        ground = ("rail", 0, "", "", False)
        nodes = tuple(RouteNode((i << 35, 0), ground) for i in range(len(points)))
        edges = (
            (0, 1),
            (1, 2),
            (2, 3),
            (4, 2),
            (2, 5),
            (5, 6),
            (5, 7),
            (1, 8),
            (9, 10),
        )
        courses = tuple(
            ((nodes[a], nodes[b]), shapely.LineString((points[a], points[b])))
            for a, b in edges
        )
        graph = SimpleNamespace(
            rail_paths=tuple(
                SimpleNamespace(nodes=tuple(nodes[i] for i in route))
                for route in ((1, 2, 3), (4, 2, 5))
            ),
            portals=(),
        )
        ballast_top = BALLAST_DEPTH + 0.4
        support = SurfaceSampler(
            Mesh(
                [
                    (-80, -3, ballast_top),
                    (-69, -3, ballast_top),
                    (-69, 3, ballast_top),
                    (-80, 3, ballast_top),
                ],
                [(0, 1, 2), (0, 2, 3)],
            )
        )
        anchor = _anchor(shapely.LineString((points[0], (-69, 0))), support)
        bed = fit_anchored_ground_turnouts(
            courses,
            graph,
            shapely.box(-85, -23, 75, 25),
            shapely.Polygon(),
            lambda xy: np.zeros(len(xy)),
            (),
            (),
            anchor,
            lambda _: SimpleNamespace(track=RailRecipe()),
        )
        self.assertIsNotNone(bed)
        [diamond] = bed.layout.diamonds
        first, last = bed.layout.turnouts
        self.assertEqual(first.main.coords[0], points[0])
        self.assertEqual(first.main.coords[-1], diamond.axes[0].coords[0])
        self.assertEqual(diamond.axes[1].coords[-1], last.main.coords[0])
        self.assertEqual(last.main.coords[0], last.branch.coords[0])
        self.assertEqual(bed.layout.ordinary, (courses[-1][1],))
        partition = bed.formation.surface.partition_heights
        np.testing.assert_allclose(
            partition(np.array([points[0]])), ballast_top, atol=1e-6, rtol=0
        )
        self.assertIn("rail head", {name for name, *_ in bed.product()[1]})

    def test_short_diamond_arm_uses_the_proven_source_continuation(self):
        stock = shapely.LineString([(-32, 0), (32, 0)])
        short = shapely.LineString([(-9, -0.75), (22, 22 / 12)])
        source = shapely.LineString([(-28, -28 / 12), (22, 22 / 12)])
        recipe = RailRecipe()
        self.assertIsNone(_full_crossing(stock, short, (), recipe))
        crossing = _full_crossing(stock, short, (source,), recipe)
        self.assertLess(crossing.coords[0][0], -17)
        self.assertTrue(source.buffer(1e-6).covers(crossing))
        axes = (stock, crossing)
        layout = TrackLayout((), (), (RailDiamond(frozenset(range(4)), axes),))
        self.assertIsNotNone(plan_switch_hardware(layout, axes, ballast_area(axes)))

    def test_seating_a_parallel_rail_keeps_the_end_of_the_other_route(self):
        primary = shapely.LineString([(-42, 0), (42, 0)])
        parallel = shapely.LineString([(-41, 2.9), (-12, 2.9)])
        extent = shapely.box(-45, -5, 45, 8)
        [(formation, products)] = plan_surface_rail(
            (),
            extent,
            lambda xy: 0.008 * xy[:, 0],
            blocked=(),
            routes=(primary, parallel),
        )
        tail = shapely.LineString([(0, 0), (-42, 0)])
        anchor = _anchor(shapely.LineString([(0, 0), (5, 0)]), formation.surface)
        retained, _ = retain_rail_tail(formation, products, tail, anchor)
        self.assertEqual(retained.running_axes, (tail, parallel))
        self.assertEqual(retained.layout.ordinary, (tail, parallel))
        self.assertTrue(retained.footprint.covers(parallel))
        through_parallel = _anchor(
            shapely.LineString([(-15, 0), (0, 0)]), formation.surface
        )
        self.assertIsNone(
            retain_rail_tail(
                formation,
                products,
                shapely.LineString([(-15, 0), (-42, 0)]),
                through_parallel,
            )
        )

    def test_deck_terminal_with_no_clear_approach_leaves_the_ground_blocked(self):
        axis = shapely.LineString([(0, 0), (20, 0)])
        extent = shapely.box(-25, -10, 25, 10)
        allowed = shapely.box(-22, 4, 22, 8)
        remaining = rail_terminal_clearance(
            (axis,), allowed, extent.difference(allowed), extent, {(0, 0)}
        )
        self.assertTrue(remaining.equals(allowed))

    def test_deck_edge_diamond_keeps_stock_and_crossover_as_distinct_routes(self):
        stock = {"class": "rail", "subclass": "rail"}
        crossover = stock | {"service": "crossover"}
        bridge = {"brunnel": "bridge", "layer": 1}
        graph = route_graph(
            {
                WEST: layer(
                    way(1, [(12, 54), (64, 64)], stock | bridge),
                    way(2, [(12, 74), (64, 64)], crossover | bridge),
                    way(3, [(64, 64), (116, 74)], stock),
                    way(4, [(64, 64), (116, 54)], crossover),
                    way(5, [(4, 52), (12, 54)], stock),
                    way(6, [(4, 76), (12, 74)], crossover),
                    extent=128,
                )
            }
        )
        self.assertEqual(len(graph.portals), 2)
        layout = bridge_track_layout(graph, metric, ALIGNMENT_ALLOWANCE_M)
        [diamond] = layout.diamonds
        for axis in diamond.axes:
            self.assertLess(axis.distance(shapely.Point(0.0, 0.0)), 1e-6)
        one, two = diamond.axes
        self.assertTrue(one.crosses(two))
        transfers = {
            (a, b) for a, b in graph.connections("rail") if a.domain != b.domain
        }
        self.assertEqual(
            {a.point for a, _ in transfers}, {p.ground.point for p in graph.portals}
        )

    def test_mapped_deck_port_is_retained_in_the_crossing_candidate(self):
        rail = {"class": "rail", "subclass": "rail"}
        tiles = {
            WEST: layer(
                way(1, [(8, 48), (121, 48)], rail),
                way(2, [(8, 64), (121, 64)], rail),
                way(3, [(31, 47), (107, 63)], rail | {"service": "crossover"}),
                way(4, [(8, 42), (31, 47)], rail | {"brunnel": "bridge", "layer": 1}),
                extent=128,
            )
        }
        graph = route_graph(tiles)
        [portal] = graph.portals
        [crossover] = graph.deck_rail_geometry.crossovers
        self.assertIn(portal.ground, crossover.turnouts)
        self.assertEqual(len(crossover.crossings), 1)
        self.assertNotIn(portal.ground, graph.rail_geometry.crossovers[0].turnouts)

    def test_shallow_crossing_spans_a_supported_deck_and_ground(self):
        ground = tuple(
            shapely.LineString([(-4, -4 * slope), (42, 42 * slope)])
            for slope in (0, 0.07)
        )
        tracks = tuple(
            shapely.LineString([(-42, -42 * slope), (-4, -4 * slope)])
            for slope in (0, 0.07)
        )
        outline = shapely.union_all(
            shapely.buffer(ground, BALLAST_WIDTH / 2, cap_style="flat"), grid_size=1e-6
        )
        deck = ElevatedRailDeck(
            shapely.union_all(
                shapely.buffer(tracks, 2.2, cap_style="flat"), grid_size=1e-6
            ),
            tracks,
            tracks,
            (),
            np.array([1.0, 0.0]),
            0.8,
            "rail",
            (),
        )
        layout = TrackLayout((), (), (RailDiamond(frozenset(range(4)), ground),))
        self.assertIsNone(plan_switch_hardware(layout, ground, outline))
        formation, hardware = fit_deck_crossing(
            outline,
            layout,
            (deck,),
            shapely.box(-42, -14, 42, 14),
            lambda xy: np.zeros(len(xy)),
            (),
            (),
            (),
        )
        self.assertEqual(
            set(formation.deck_hardware), {(id(deck), track) for track in tracks}
        )
        on_deck = np.array([[-40.0, 0.0], [-18.0, -0.6], [-5.0, 0.0]])
        self.assertFalse(shapely.intersects_xy(formation.footprint, *on_deck.T).any())
        floor = formation.surface.partition_heights
        np.testing.assert_allclose(
            floor(on_deck), deck.elevation + BALLAST_DEPTH, atol=2e-7
        )
        self.assertGreater(
            sum(len(faces) for name, _, faces in hardware if name == "rail head"), 0
        )
        apron = outline.intersection(shapely.box(-5, -4, -1, 4), grid_size=1e-6)
        extended_deck = replace(
            deck, footprint=deck.footprint.union(apron, grid_size=1e-6)
        )
        ground_outline = outline.difference(extended_deck.footprint, grid_size=1e-6)
        diamond = layout.diamonds[0]
        combined = replace(
            layout,
            diamonds=(
                replace(
                    diamond,
                    axes=tuple(
                        shapely.LineString([*track.coords[:-1], *axis.coords])
                        for track, axis in zip(tracks, diamond.axes, strict=True)
                    ),
                ),
            ),
        )
        inputs = (
            ground_outline,
            combined,
            extended_deck,
            tracks,
            lambda xy: np.zeros(len(xy)),
            (),
            (),
            np.array([[-1.0, 0.0]]),
            layout,
        )
        self.assertIsNone(_fit_formation(*inputs))
        joined, products = _fit_formation(*inputs, deck_bed=apron)
        point = np.array([[-2.0, 0.0]])
        np.testing.assert_allclose(
            joined.surface.partition_heights(point), 0.98, atol=2e-7
        )
        infill = [(p, f) for material, p, f in products if material == "rail ballast"]
        [ballast] = infill
        np.testing.assert_allclose(
            indexed_surface_elevations(ballast)(point), 0.98, atol=2e-7
        )
        neighbour = shapely.LineString([(-42, 0.03), (-8, 0.03)])
        conflicting = replace(deck, tracks=(*tracks, neighbour))
        self.assertIsNone(
            fit_deck_crossing(
                outline,
                layout,
                (conflicting,),
                shapely.box(-42, -14, 42, 14),
                lambda xy: np.zeros(len(xy)),
                (),
                (),
                (),
            )
        )

    def _fixture(self, *, segmented=False, perpendicular=False, turnout=False):
        across = (
            [(64, 9), (64, 64), (64, 119)]
            if perpendicular
            else [(9, 85), (64, 64), (119, 43)]
        )
        tracks = ([(9, 64), (64, 64), (119, 64)], across)
        if turnout:
            tracks[0].insert(-1, (88, 64))
            tracks = (*tracks, [(88, 64), (119, 70)])
        if segmented:
            tracks = tuple(part for track in tracks for part in (track[:2], track[1:]))
        tags = {"class": "rail", "subclass": "rail"}
        ways = [way(i, track, tags) for i, track in enumerate(tracks, 1)]
        graph = route_graph({WEST: layer(*ways, extent=128)})
        courses = tuple(surface_rail_courses(graph, metric))
        return graph, courses, tags, tracks

    def _world(self, fixture, height, radius=61, *, journey=None):
        graph, courses, tags, tracks = fixture
        return assemble(
            SimpleNamespace(
                height=height,
                rail_route=journey,
                metric=metric,
                transport_graph=graph,
                surface_rail_courses=courses,
                surface_rail_lines=tuple(
                    surface_rail_lines(graph, metric, source_only=True)
                ),
                features=[
                    (
                        "transportation",
                        shapely.LineString((np.asarray(track) - 64) * [1, -1]),
                        tags,
                    )
                    for track in tracks
                ],
            ),
            radius,
        )

    def test_fixed_crossing_keeps_the_two_mapped_paths_and_open_flangeways(self):
        graph, courses, tags, tracks = self._fixture()
        [diamond] = track_layout(
            courses, ALIGNMENT_ALLOWANCE_M, paths=graph.paths
        ).diamonds
        axes = diamond.axes
        self.assertTrue(axes[0].crosses(axes[1]))
        outline = shapely.union_all(
            shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat")
        )
        hardware = plan_switch_hardware(TrackLayout((), (), (diamond,)), axes, outline)
        self.assertIsNotNone(hardware)
        self.assertFalse(hardware.heads.intersects(hardware.flangeways))
        for axis in axes:
            for offset in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
                running = shapely.offset_curve(axis, offset)
                gaps = [
                    part
                    for part in shapely.get_parts(running.difference(hardware.heads))
                    if part.length > 1e-4
                ]
                self.assertEqual(len(gaps), 2)
                self.assertTrue(
                    all(hardware.flangeways.buffer(1e-5).covers(gap) for gap in gaps)
                )

        product = self._world(
            (graph, courses, tags, tracks), lambda xy: 0.015 * xy[:, 0]
        )
        ballast = indexed_surface_elevations(product["rail ballast"])
        for axis in axes:
            stations = np.linspace(0.5, axis.length - 0.5, 111)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
            z = ballast(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(
                np.abs(np.diff(z) / np.diff(stations)).max(), MAXIMUM_RAIL_GRADE + 1e-6
            )
        self.assertIn("rail head", product)
        self.assertIn("rail sleeper", product)

    def test_diamond_and_nearby_turnout_share_the_connected_formation(self):
        fixture = self._fixture(turnout=True)
        graph, courses, _, _ = fixture
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.paths)
        [diamond] = layout.diamonds
        [turnout] = layout.turnouts
        self.assertEqual(diamond.axes[0].intersection(turnout.main).geom_type, "Point")
        self.assertGreaterEqual(len(diamond.members & set(turnout.members)), 1)

        def terrain(xy):
            x = xy[:, 0]
            return 0.01 * x + 0.55 * np.exp(-(((x - 12) / 2.5) ** 2))

        product = self._world(fixture, terrain)
        ballast = indexed_surface_elevations(product["rail ballast"])
        for axis in layout.axes:
            stations = np.linspace(0.2, axis.length - 0.2, 121)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
            z = ballast(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(
                np.abs(np.diff(z) / np.diff(stations)).max(), MAXIMUM_RAIL_GRADE + 1e-6
            )
        height = ballast(np.c_[12 + SPACING_M * np.array([-1, 0, 1]), [0, 0, 0]])
        change = abs(height[0] - 2 * height[1] + height[2]) / SPACING_M**2
        self.assertLessEqual(change, MAXIMUM_GRADE_CHANGE + 1e-6)

    def test_perpendicular_tracks_each_have_sleepers_away_from_the_crossing(self):
        graph, courses, _, _ = self._fixture(perpendicular=True)
        [diamond] = track_layout(
            courses, ALIGNMENT_ALLOWANCE_M, paths=graph.paths
        ).diamonds
        outline = shapely.union_all(
            shapely.buffer(diamond.axes, BALLAST_WIDTH / 2, cap_style="flat")
        )
        hardware = plan_switch_hardware(
            TrackLayout((), (), (diamond,)), diamond.axes, outline
        )
        self.assertTrue(hardware.sleepers.intersects(shapely.box(29, -1.5, 32, 1.5)))
        self.assertTrue(hardware.sleepers.intersects(shapely.box(-1.5, 29, 1.5, 32)))

    def test_shallow_diamond_keeps_both_flange_clearances_open(self):
        length = 32
        across = length * tan(radians(4))
        axes = tuple(
            rotate(shapely.LineString(((-length, -rise), (length, rise))), 11)
            for rise in (0, across)
        )
        outline = shapely.union_all(
            shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat"), grid_size=1e-6
        )
        diamond = RailDiamond(frozenset(range(4)), axes)
        hardware = plan_switch_hardware(TrackLayout((), (), (diamond,)), axes, outline)
        self.assertIsNotNone(hardware)
        self.assertEqual(hardware.tread.intersection(hardware.flangeways).area, 0)
        mean = radians(13)
        direction = np.array([cos(mean), sin(mean)])
        central_sleepers = [
            part
            for part in shapely.get_parts(hardware.sleepers)
            if part.centroid.distance(shapely.Point(0, 0)) < 4
        ]
        self.assertGreaterEqual(len(central_sleepers), 8)
        for sleeper in central_sleepers:
            station = shapely.get_coordinates(sleeper) @ direction
            self.assertAlmostEqual(
                np.ptp(station), RailRecipe().sleeper_width_m, places=5
            )
        machined_zone = hardware.flangeways.buffer(8e-6)
        for axis in axes:
            for offset in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
                running = shapely.offset_curve(axis, offset)
                gaps = shapely.get_parts(
                    running.difference(hardware.tread.buffer(3e-6))
                )
                gaps = [gap for gap in gaps if gap.length > 1e-5]
                self.assertEqual(len(gaps), 2)
                self.assertTrue(all(machined_zone.covers(gap) for gap in gaps))

    def test_graded_diamond_mesh_keeps_full_flange_depth(self):
        axes = (
            shapely.LineString([(-24, 0), (24, 0)]),
            shapely.LineString([(-24, -2), (24, 2)]),
        )
        layout = TrackLayout((), (), (RailDiamond(frozenset(range(4)), axes),))
        outline = ballast_area(axes)

        def grade(xy):
            return 0.02 * xy[:, 0]

        bed = patch_mesh(outline, grade, np.zeros(2), 1)
        hardware = plan_switch_hardware(layout, axes, outline)
        self.assertIsNotNone(hardware)
        products = switch_meshes(hardware, layout, outline, bed)
        room = hardware.flangeways.buffer(-1e-4).intersection(
            shapely.box(-14, -3, 14, 3)
        )
        sections = shapely.constrained_delaunay_triangles(room)
        xy = shapely.get_coordinates(sections).reshape(-1, 4, 2)[:, :3]
        z = grade(xy.reshape(-1, 2)).reshape(xy.shape[:2]) + RAIL_TOP_ABOVE_BED
        floor = np.dstack((xy, z - FLANGEWAY_DEPTH_M))
        clearance = ClearanceCut(floor, FLANGEWAY_DEPTH_M + 1e-4)
        self.assertFalse(
            any(clearance.intersects_surface(v, f) for _, v, f in products)
        )
        deeper = ClearanceCut(floor - [0, 0, 0.02], FLANGEWAY_DEPTH_M + 0.02)
        self.assertTrue(any(deeper.intersects_surface(v, f) for _, v, f in products))

    def test_local_diamond_preserves_the_stock_profile_at_both_seats(self):
        stock = shapely.LineString([(-45, 0), (45, 0)])
        branch = shapely.LineString([(-30, -5), (30, 5)])
        diamond = RailDiamond(frozenset(range(4)), (stock, branch))
        extent = shapely.box(-50, -10, 50, 10)

        def ground(xy):
            return 0.015 * xy[:, 0]

        ordinary = plan_surface_rail((), extent, ground, blocked=(), routes=(stock,))
        formations = ordinary.copy()
        seat_ground_diamonds(
            formations,
            (diamond,),
            extent,
            ground,
            shapely.Polygon(),
            (),
            (),
            default_rail_design,
        )
        left, right, seated = formations
        profile = seated[0].surface.partition_heights
        original = ordinary[0][0].surface.partition_heights
        for tail, terminal in zip((left, right), seated[0].open_ends, strict=True):
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    terminal, np.linspace(0, terminal.length, 17)
                )
            )
            np.testing.assert_allclose(profile(points), original(points), atol=2e-7)
            self.assertLess(
                tail[0].footprint.intersection(seated[0].footprint).area, 1e-6
            )
        self.assertTrue(seated[0].layout.diamonds[0].axes[0].crosses(branch))

        covered = ordinary.copy()
        seat_ground_diamonds(
            covered,
            (diamond,),
            extent,
            ground,
            shapely.box(1, -2, 3, 2),
            (),
            (),
            default_rail_design,
        )
        self.assertIs(covered[0], ordinary[0])
        self.assertEqual(len(covered), 1)

    def test_local_diamond_seats_both_mapped_crossover_approaches(self):
        stock = shapely.LineString([(-48, 0), (48, 0)])
        crossing = shapely.LineString([(-40, -8), (40, 8)])
        left = shapely.LineString([(-43, -8.6), (-18, -3.6)])
        right = shapely.LineString([(18, 3.6), (43, 8.6)])
        extent = shapely.box(-50, -13, 50, 13)
        low, high = [shapely.LineString((end, (0, 0))) for end in crossing.coords]
        members = tuple(((), axis) for axis in (stock, low, high))
        diamond = RailDiamond(frozenset(range(len(members))), (stock, crossing))

        def height(xy):
            return 0.01 * xy[:, 0]

        formations = plan_surface_rail(
            (), extent, height, blocked=(), routes=(stock, left, right)
        )
        originals = tuple(f for f, _ in formations)
        seat_ground_diamonds(
            formations,
            (diamond,),
            extent,
            height,
            shapely.Polygon(),
            (),
            (),
            default_rail_design,
            courses=members,
        )
        (seated,) = [f for f, _ in formations if f.layout and f.layout.diamonds]
        self.assertEqual(len(seated.open_ends), 4)
        self.assertEqual(len(formations), 5)
        for old in originals:
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    shapely.LineString(old.centreline), [0.1, 0.5, 0.9], normalized=True
                )
            )
            expected = old.surface.partition_heights(points)
            profiles = np.asarray(
                [
                    np.where(
                        shapely.intersects_xy(f.footprint, *points.T),
                        f.surface.partition_heights(points),
                        np.nan,
                    )
                    for f, _ in formations
                ]
            )
            np.testing.assert_allclose(np.nanmax(profiles, axis=0), expected, atol=2e-7)

    def test_linked_diamonds_replace_fragmented_stock_and_keep_the_seats(self):
        rail = {"class": "rail", "subclass": "rail"}
        graph = route_graph(
            {
                WEST: layer(
                    way(1, [(4, 64), (46, 64), (82, 64), (124, 64)], rail),
                    way(2, [(17, 74), (46, 64), (75, 54)], rail),
                    way(3, [(53, 74), (82, 64), (111, 54)], rail),
                    extent=128,
                )
            }
        )
        courses = tuple(surface_rail_courses(graph, metric))
        network = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        second = next(
            d
            for d in network.diamonds
            if d.axes[0].dwithin(shapely.Point(18, 0), 1e-6)
            and d.axes[1].dwithin(shapely.Point(18, 0), 1e-6)
        )
        other = next(
            axis for axis in second.axes if not axis.covers(shapely.Point(0, 0))
        )
        stock = substring(other, 11, other.length - 11)
        through = shapely.LineString([(-3, 0), (60, 0)])
        layout = TrackLayout((), (), (replace(second, axes=(stock, through)),))
        extent = shapely.box(-60, -15, 60, 15)

        def height(xy):
            return 0.005 * xy[:, 0]

        bed = fit_rail_bed(
            ballast_area(layout.axes), layout, layout.axes, height, (), ()
        )
        existing, hardware = bed.product()
        existing = replace(
            existing,
            open_ends=tuple(
                _anchor(axis, existing.surface).section
                for axis in (stock, stock.reverse())
            ),
        )
        ordinary = [
            bed
            for axis in (
                substring(other, 0, 11),
                substring(other, other.length - 11, other.length),
                shapely.LineString([(-45, 0), (-23, 0)]),
                shapely.LineString([(-23, 0), (-3, 0)]),
            )
            for bed in plan_surface_rail((), extent, height, blocked=(), routes=(axis,))
        ]
        original = [*ordinary, (existing, hardware)]
        result = join_linked_diamonds(
            original,
            courses,
            graph.rail_paths,
            extent,
            height,
            shapely.Polygon(),
            (),
            (),
            default_rail_design,
        )
        (joined,) = [f for f, _ in result if f.layout and len(f.layout.diamonds) == 2]
        self.assertEqual(len(result), 4)
        self.assertEqual(len(joined.open_ends), 3)
        for axis in joined.running_axes:
            stations = np.linspace(0, axis.length, 61)
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(axis, stations)
            )
            elevations = joined.surface.partition_heights(points)
            self.assertTrue(np.isfinite(elevations).all())
            self.assertLessEqual(
                abs(np.diff(elevations) / np.diff(stations)).max(),
                MAXIMUM_RAIL_GRADE + 1e-6,
            )
        for terminal in joined.open_ends:
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    terminal, np.linspace(0, terminal.length, 17)
                )
            )
            (previous,) = [
                f for f, _ in ordinary if f.footprint.buffer(4e-6).covers(terminal)
            ]
            np.testing.assert_allclose(
                joined.surface.partition_heights(points),
                previous.surface.partition_heights(points),
                atol=3e-6,
            )
        blocked = shapely.box(-22, -1, -20, 1)
        self.assertIs(
            join_linked_diamonds(
                original,
                courses,
                graph.rail_paths,
                extent,
                height,
                blocked,
                (),
                (),
                default_rail_design,
            ),
            original,
        )

    def test_four_arms_with_no_through_path_evidence_do_not_become_a_diamond(self):
        graph, courses, _, _ = self._fixture(segmented=True)
        self.assertEqual(len(courses), 4)
        self.assertEqual(
            track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.paths).diamonds, ()
        )

    def _crossover_fixture(
        self,
        *,
        ambiguous=False,
        middle=True,
        near_stock_end=False,
        connected=False,
        connected_both=False,
        split_mapped_track=False,
        stock_start=8,
    ):
        stock_levels = (48, 56, 64) if middle else (48, 64)
        tracks = [[(8, y), (120, y)] for y in stock_levels]
        if ambiguous:
            tracks.append([(8, 50), (120, 50)])
        tracks.append([(30, 49), (96, 63)])
        if near_stock_end:
            tracks = [
                [(35, 48), (124, 48)],
                [(8, 60), (124, 60)],
                [(34, 47), (117, 59)],
            ]
        if connected or connected_both:
            tracks[0][0] = (stock_start, 48)
            tracks[0].insert(1, (30, 48))
            tracks[-1][0] = (30, 48)
        if connected_both:
            tracks[-2].insert(1, (96, 64))
            tracks[-1][-1] = (96, 64)
        if split_mapped_track:
            first, joint, last = tracks[0]
            tracks[:1] = [[first, joint], [joint, last]]
        tags = {"class": "rail", "subclass": "rail"}
        ways = [way(i, track, tags) for i, track in enumerate(tracks, 1)]
        ways[-1]["properties"] = tags | {"service": "crossover"}
        graph = route_graph({WEST: layer(*ways, extent=128)})
        self.assertEqual(graph, route_graph({WEST: layer(*ways[::-1], extent=128)}))
        return graph, tuple(surface_rail_courses(graph, metric)), tags, tracks

    def test_mapped_crossover_joins_both_stock_rails_and_crosses_the_middle_track(self):
        fixture = self._crossover_fixture()
        graph, courses, _, _ = fixture
        [crossover] = graph.rail_geometry.crossovers
        [crossing] = crossover.crossings
        self.assertNotIn(crossing, graph.paths[-1].nodes)
        self.assertEqual(
            graph.rail_paths[-1].nodes,
            (crossover.turnouts[0], crossing, crossover.turnouts[1]),
        )
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        self.assertEqual(len(layout.turnouts), 2)
        [diamond] = layout.diamonds
        self.assertTrue(diamond.axes[0].crosses(diamond.axes[1]))
        world = self._world(fixture, lambda xy: 0.01 * xy[:, 0])
        ballast = indexed_surface_elevations(world["rail ballast"])
        for axis in layout.axes:
            stations = np.linspace(0.2, axis.length - 0.2, 61)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
            grade = np.diff(ballast(xy)) / np.diff(stations)
            self.assertTrue(np.isfinite(grade).all())
            self.assertLessEqual(abs(grade).max(), MAXIMUM_RAIL_GRADE + 1e-6)
        self.assertIn("rail head", world)
        self.assertIn("rail sleeper", world)

    def test_crossover_with_two_possible_stock_rails_keeps_source_topology(self):
        graph, _, _, _ = self._crossover_fixture(ambiguous=True)
        self.assertIsNone(graph.rail_geometry)
        self.assertEqual(graph.rail_paths, graph.paths)

    def test_connected_crossover_recovers_the_unnoded_crossing(self):
        fixture = self._crossover_fixture(connected_both=True)
        graph, courses, _, _ = fixture
        (crossing,) = graph.rail_geometry.crossovers
        (pivot,) = crossing.crossings
        source = next(path for path in graph.paths if path.source == crossing.source)
        self.assertEqual(crossing.turnouts, (source.nodes[0], source.nodes[-1]))
        self.assertEqual(sum(pivot in path.nodes for path in graph.rail_paths), 2)
        self.assertTrue(all(pivot not in edge for edge in graph.connections("rail")))
        (diamond,) = track_layout(
            courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths
        ).diamonds
        world = self._world(fixture, lambda xy: 0.01 * xy[:, 0])
        ballast = indexed_surface_elevations(world["rail ballast"])
        for axis in diamond.axes:
            stations = np.linspace(0.2, axis.length - 0.2, 101)
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(axis, stations)
            )
            elevations = ballast(points)
            self.assertTrue(np.isfinite(elevations).all())
            self.assertLessEqual(
                abs(np.diff(elevations) / np.diff(stations)).max(), 0.030001
            )

    def test_yard_connector_reaches_both_tracks_within_tile_uncertainty(self):
        rail = {"class": "rail", "subclass": "rail"}
        siding = rail | {"service": "siding"}
        for gap, count in ((3, 1), (1, 2)):
            graph = route_graph(
                {
                    WEST: layer(
                        way(1, [(8, 48), (120, 48)], rail),
                        way(2, [(8, 60), (120, 60)], siding),
                        way(2, [(32, 59), (104, 48 + gap)], siding),
                        extent=128,
                    )
                }
            )
            self.assertEqual(len(graph.rail_geometry.terminal_joins), count)
            self.assertEqual(len(graph.paths[0].nodes), 2)
            courses = tuple(surface_rail_courses(graph, metric))
            layout = track_layout(
                courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths
            )
            self.assertEqual(len(layout.turnouts), count)
            if count == 2:
                for branch in (False, True):
                    plan = plan_switch_hardware(
                        layout,
                        layout.axes,
                        ballast_area(layout.axes),
                        required_positions=((0, branch), (1, branch)),
                    )
                    self.assertEqual(plan.positions, (branch, branch))

    def test_overshooting_yard_branch_fits_a_turnout_on_the_stock_axis(self):
        rail = {"class": "rail", "subclass": "rail"}
        stock = [(8, 48), (120, 48)]
        branch = [(32, 47), (104, 54)]
        graph = route_graph(
            {
                WEST: layer(
                    way(1, stock, rail),
                    way(2, branch, rail | {"service": "yard"}),
                    extent=128,
                )
            }
        )
        [terminal] = graph.rail_geometry.terminal_joins
        self.assertEqual(terminal, graph.rail_paths[1].nodes[0])
        self.assertIn(terminal, graph.rail_paths[0].nodes[1:-1])
        self.assertNotIn(terminal, graph.paths[0].nodes)
        courses = tuple(surface_rail_courses(graph, metric))
        geometry = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        [turnout] = geometry.turnouts
        self.assertFalse(geometry.diamonds)
        world = self._world(
            (graph, courses, rail, (stock, branch)), lambda xy: np.zeros(len(xy))
        )
        ballast = indexed_surface_elevations(world["rail ballast"])
        heads = indexed_surface_elevations(world["rail head"])
        for axis in (turnout.main, turnout.branch):
            samples = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    axis, np.linspace(0.1, axis.length - 0.1, 129)
                )
            )
            np.testing.assert_allclose(ballast(samples), BALLAST_DEPTH, atol=1e-6)
        axis = turnout.main
        x = np.linspace(axis.bounds[0] + 0.1, axis.bounds[2] - 0.1, 129)
        for side in (-0.5, 0.5):
            self.assertTrue(
                np.isfinite(
                    heads(np.c_[x, np.full_like(x, 16 + side * RAIL_HEAD_SPACING_M)])
                ).all()
            )

    def test_yard_end_needs_one_overshot_stock_axis_on_its_level(self):
        rail = {"class": "rail", "subclass": "rail"}
        for branch, tags, extra in (
            ([(32, 49), (104, 54)], rail, ()),
            ([(32, 47), (104, 54)], rail | {"brunnel": "bridge", "layer": 1}, ()),
            ([(32, 47), (104, 54)], rail, (way(3, [(8, 46), (120, 46)], rail),)),
            ([(8, 44), (121, 53)], rail, ()),
        ):
            with self.subTest(branch=branch, tags=tags, extra=extra):
                graph = route_graph(
                    {
                        WEST: layer(
                            way(1, [(8, 48), (120, 48)], tags),
                            way(2, branch, rail | {"service": "yard"}),
                            *extra,
                            extent=128,
                        )
                    }
                )
                self.assertIsNone(graph.rail_geometry)

    def test_grouped_yard_link_overshoots_two_distinct_tracks(self):
        tags = {"class": "rail", "subclass": "rail", "service": "yard"}
        lines = ([(8, 48), (120, 48)], [(8, 64), (120, 64)], [(24, 47), (104, 65)])
        graph = route_graph(
            {WEST: layer(*(way(1, line, tags) for line in lines), extent=128)}
        )
        self.assertEqual(len(graph.rail_geometry.terminal_joins), 2)
        self.assertEqual(len(graph.paths[0].nodes), 2)
        courses = tuple(surface_rail_courses(graph, metric))
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        self.assertEqual(len(layout.turnouts), 2)
        self.assertFalse(layout.diamonds)

    def test_diverging_yard_lines_share_a_fork_after_stock_contact_recovery(self):
        rail = {"class": "rail", "subclass": "rail"}
        yard = rail | {"service": "yard"}
        stock = [(8, 48), (120, 48)]
        through = [(27, 47), (50, 53), (116, 53)]
        spur = [(63, 54), (106, 61)]
        graph = route_graph(
            {
                WEST: layer(
                    way(1, stock, rail),
                    way(2, through, yard),
                    way(2, spur, yard),
                    extent=128,
                )
            }
        )
        first, fork = graph.rail_geometry.terminal_joins
        self.assertIn(first, graph.rail_paths[0].nodes)
        paths = [path for path in graph.rail_paths if path.source[1] == 2]
        self.assertTrue(all(fork in path.nodes for path in paths))
        self.assertTrue(all(fork not in path.nodes for path in graph.paths))
        courses = tuple(surface_rail_courses(graph, metric))
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        self.assertEqual(len(layout.turnouts), 2)
        world = self._world(
            (graph, courses, rail, (stock, through, spur)), lambda xy: xy[:, 0] * 0.01
        )
        ballast = indexed_surface_elevations(world["rail ballast"])
        for axis in layout.axes:
            distance = np.linspace(0.1, axis.length - 0.1, 51)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, distance))
            self.assertTrue(np.isfinite(ballast(xy)).all())

    def test_nearby_yard_ends_require_divergence_on_one_grouped_feature(self):
        yard = {"class": "rail", "subclass": "rail", "service": "yard"}
        through = way(1, [(8, 48), (120, 48)], yard)
        for feature, points in (
            (1, [(32, 49), (105, 49)]),
            (2, [(32, 49), (105, 56)]),
        ):
            with self.subTest(feature=feature, points=points):
                graph = route_graph(
                    {
                        WEST: layer(
                            through,
                            way(feature, points, yard),
                            extent=128,
                        )
                    }
                )
                self.assertIsNone(graph.rail_geometry)

    def test_a_tunnel_approach_follows_its_track_through_a_recovered_diamond(self):
        graph, _, _, _ = self._crossover_fixture()
        [crossing] = graph.rail_geometry.crossovers[0].crossings
        paths = [path.nodes for path in graph.rail_paths if crossing in path.nodes]
        self.assertEqual(len(paths), 2)
        extend = ground_rail_extensions(graph, metric)
        for nodes in paths:
            i = nodes.index(crossing)
            points = metric(
                *np.asarray([geography(n.point) for n in nodes[i - 1 : i + 2]]).T
            )
            for direction in (points, points[::-1]):
                lead = shapely.LineString(direction[:2])
                joined = extend(lead, lead.length + 0.01)
                np.testing.assert_allclose(joined.coords, direction)

    def test_crossover_with_a_mapped_joint_recovers_the_remaining_end(self):
        for split_mapped_track in (False, True):
            with self.subTest(split_mapped_track=split_mapped_track):
                fixture = self._crossover_fixture(
                    middle=False, connected=True, split_mapped_track=split_mapped_track
                )
                graph, courses, _, _ = fixture
                [crossover] = graph.rail_geometry.crossovers
                first, last = crossover.turnouts
                original = {
                    i for i, path in enumerate(graph.paths) if first in path.nodes
                }
                self.assertEqual(len(original), 2 + split_mapped_track)
                self.assertEqual(
                    original,
                    {
                        i
                        for i, path in enumerate(graph.rail_paths)
                        if first in path.nodes
                    },
                )
                self.assertFalse(any(last in path.nodes for path in graph.paths))
                self.assertEqual(
                    sum(last in path.nodes for path in graph.rail_paths), 2
                )
                layout = track_layout(
                    courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths
                )
                self.assertEqual(len(layout.turnouts), 2)
                world = self._world(fixture, lambda xy: 0.01 * xy[:, 0])
                ballast = indexed_surface_elevations(world["rail ballast"])
                for turn in layout.turnouts:
                    stations = np.linspace(0.2, turn.branch.length - 0.2, 61)
                    xy = shapely.get_coordinates(
                        shapely.line_interpolate_point(turn.branch, stations)
                    )
                    self.assertTrue(np.isfinite(ballast(xy)).all())

    def test_crossover_uses_a_short_stem_that_can_carry_the_switch_hardware(self):
        for stock_start, continuous in ((26, True), (27, False)):
            with self.subTest(stock_start=stock_start):
                fixture = self._crossover_fixture(
                    middle=False, connected=True, stock_start=stock_start
                )
                graph, courses, _, _ = fixture
                layout = track_layout(
                    courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths
                )
                turnout = min(layout.turnouts, key=lambda turn: turn.main.length)
                world = self._world(fixture, lambda xy: 0.01 * xy[:, 0])
                elevation = indexed_surface_elevations(world["rail ballast"])
                stations = np.linspace(0.2, turnout.branch.length - 0.2, 61)
                points = shapely.get_coordinates(
                    shapely.line_interpolate_point(turnout.branch, stations)
                )
                self.assertEqual(np.isfinite(elevation(points)).all(), continuous)

    def test_crossover_uses_the_observed_intersection_inside_the_stock_end(self):
        fixture = self._crossover_fixture(middle=False, near_stock_end=True)
        graph, courses, _, _ = fixture
        [crossover] = graph.rail_geometry.crossovers
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        self.assertEqual(len(layout.turnouts), 2)
        self.assertEqual(len(crossover.turnouts), 2)
        self.assertTrue(
            all(
                node not in path.nodes
                for path in graph.paths
                for node in crossover.turnouts
            )
        )
        world = self._world(fixture, lambda xy: np.zeros(len(xy)))
        floor = indexed_surface_elevations(world["rail ballast"])
        rail = indexed_surface_elevations(world["rail head"])
        [branch] = [
            axis
            for _, axis in courses
            if abs(axis.coords[0][1] - axis.coords[-1][1]) > 10
        ]
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                branch, np.linspace(17, branch.length - 17, 101)
            )
        )
        self.assertTrue(np.isfinite(floor(points)).all())
        tangent = points[-1] - points[0]
        normal = tangent[::-1] * [1, -1] / np.linalg.norm(tangent)
        offset = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
        for side in (-offset, offset):
            self.assertTrue(np.isfinite(rail(points + side * normal)).all())

    def test_shared_crossover_bed_joins_both_constructed_deck_caps(self):
        graph, courses, tags, tracks = self._crossover_fixture(middle=False)
        features = [
            (
                "transportation",
                shapely.LineString((np.asarray(track) - 64) * [1, -1]),
                tags,
            )
            for track in tracks
        ]
        axes = (
            shapely.LineString([(-72, 0), (-56, 0)]),
            shapely.LineString([(-72, 15.72), (-56, 16)]),
        )
        decks = tuple(
            ElevatedRailDeck(
                axis.buffer(2.2, cap_style="flat"),
                (axis,),
                (axis,),
                (),
                np.array([1.0, 0.0]),
                elevation,
                "rail",
                (),
            )
            for axis, elevation in zip(axes, (0.8, 1.0), strict=True)
        )
        pier = shapely.box(-57.5, 0.2, -56.4, 1.4)
        [(formation, hardware)] = plan_surface_rail(
            features,
            shapely.box(-76, -76, 76, 76),
            lambda xy: np.zeros(len(xy)),
            blocked=(pier,),
            # A clipped platform contributes both an area and a line contact.
            platforms=shapely.GeometryCollection(
                [shapely.box(4, 30, 8, 34), shapely.LineString([(5, -76), (9, -76)])]
            ),
            decks=decks,
            courses=courses,
            graph=graph,
            routes=tuple(surface_rail_lines(graph, metric, source_only=True)),
        )
        self.assertEqual(len(formation.open_ends), 2)
        self.assertFalse(formation.footprint.intersects(pier))
        self.assertIn("rail head", {part[0] for part in hardware})
        for deck in decks:
            before, end = np.asarray(deck.tracks[0].coords)
            tangent = end - before
            tangent /= np.linalg.norm(tangent)
            normal = tangent[::-1] * [-1, 1]
            points = end + np.linspace(-1, 1, 31)[:, None] * BALLAST_WIDTH / 2 * normal
            floor = formation.surface.partition_heights
            np.testing.assert_allclose(
                floor(points), deck.elevation + BALLAST_DEPTH, atol=2e-7
            )
            self.assertAlmostEqual(
                np.diff(floor([end, end + 0.05 * tangent]))[0] / 0.05, 0, places=6
            )

    def test_isolated_rail_bed_reaches_its_mapped_deck_end(self):
        tags = {"class": "rail", "subclass": "rail"}
        graph = route_graph(
            {WEST: layer(way(1, [(8, 52), (114, 52)], tags), extent=128)}
        )
        courses = tuple(surface_rail_courses(graph, metric))
        ground = courses[0][1]
        axis = shapely.LineString([(-72, 11.72), (-56, 12)])
        start, end = np.asarray(axis.coords)
        tangent = end - start
        tangent /= np.linalg.norm(tangent)
        deck = ElevatedRailDeck(
            axis.buffer(2.2, cap_style="flat"),
            (axis,),
            (axis,),
            (),
            tangent,
            0.9,
            "rail",
            (),
        )
        [(formation, hardware)] = plan_surface_rail(
            [("transportation", ground, tags)],
            shapely.box(-76, -76, 76, 76),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            decks=(deck,),
            courses=courses,
            graph=graph,
            routes=(ground,),
        )
        self.assertEqual(len(formation.open_ends), 1)
        floor = formation.surface.partition_heights
        normal = tangent[::-1] * [-1, 1]
        cap = end + np.linspace(-1, 1, 31)[:, None] * BALLAST_WIDTH / 2 * normal
        np.testing.assert_allclose(floor(cap), 0.9 + BALLAST_DEPTH, atol=2e-7)
        self.assertLessEqual(
            abs(np.diff(floor([end, end + 0.05 * tangent]))[0]) / 0.05,
            MAXIMUM_RAIL_GRADE + 1e-6,
        )
        stations = np.c_[np.linspace(-54, 49, 207), np.full(207, 12.0)]
        self.assertLessEqual(
            abs(np.diff(floor(stations))).max() / 0.5, MAXIMUM_RAIL_GRADE + 1e-6
        )
        self.assertIn("rail head", {part[0] for part in hardware})

    def test_clipped_crossover_keeps_the_clear_approach_to_the_diamond(self):
        fixture = self._crossover_fixture()
        graph, courses, _, _ = fixture
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        [west] = [turn for turn in layout.turnouts if turn.branch.coords[0][0] < 0]
        [diamond] = layout.diamonds
        stem = shapely.Point(west.branch.coords[-1])
        [through] = [axis for axis in diamond.axes if axis.distance(stem) < 1e-6]
        axis = shapely.line_merge(west.branch.union(through)).intersection(
            shapely.box(-24, -20, -13, 20)
        )
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(axis, np.linspace(0, axis.length, 17))
        )
        forward = xy[-1] - xy[0]
        offset = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
        normal = forward[::-1] * [-1, 1] / np.linalg.norm(forward)
        for radius in (26, 28):
            with self.subTest(radius=radius):
                world = self._world(fixture, lambda xy: 0.01 * xy[:, 0], radius)
                rail = indexed_surface_elevations(world["rail head"])
                for side in (-offset, offset):
                    self.assertTrue(np.isfinite(rail(xy + normal * side)).all())
                ballast = indexed_surface_elevations(world["rail ballast"])(xy)
                grade = np.diff(ballast) / np.linalg.norm(np.diff(xy, axis=0), axis=1)
                self.assertTrue(np.isfinite(grade).all())
                self.assertLessEqual(abs(grade).max(), MAXIMUM_RAIL_GRADE + 1e-6)
        wider = self._world(fixture, lambda xy: 0.01 * xy[:, 0], 30)
        rail = indexed_surface_elevations(wider["rail head"])
        x = np.linspace(-28, -18, 17)
        for side in (-offset, offset):
            self.assertTrue(
                np.isfinite(rail(np.c_[x, np.full_like(x, 16 + side)])).all()
            )

    def test_clearance_cuts_do_not_leave_a_short_island_between_stock_tracks(self):
        stock = [shapely.LineString([(0, y), (100, y)]) for y in (0, 7)]
        for start, expected in (((10, 0), 2), ((48, 3.5), 3)):
            with self.subTest(start=start):
                branch = shapely.LineString([start, (90, 7)])
                tracks = plan_surface_rail(
                    (),
                    shapely.box(-5, -5, 105, 12),
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    routes=(*stock, branch),
                )
                self.assertEqual(len(tracks), expected)
                axes = [shapely.LineString(bed.centreline) for bed, _ in tracks]
                for line in stock:
                    self.assertTrue(any(axis.equals(line) for axis in axes))
                if expected == 3:
                    self.assertTrue(
                        any(axis.dwithin(shapely.Point(start), 1e-6) for axis in axes)
                    )

    def test_crop_preserves_stock_tracks_when_one_crossover_tip_is_outside(self):
        graph, courses, _, _ = self._crossover_fixture(middle=False)
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        left, right = layout.turnouts
        [link] = set(left.members).intersection(right.members)
        for bounds in ((-36, -5, 60, 20), (-60, -5, 34, 20)):
            cropped, omitted = _crop_crossovers(layout, shapely.box(*bounds))
            self.assertEqual(omitted, {link})
            self.assertFalse(cropped.turnouts)
            self.assertCountEqual(cropped.ordinary, [left.main, right.main])
        for bounds in ((-60, -5, 60, 20), (-14, -5, 60, 20)):
            kept, omitted = _crop_crossovers(layout, shapely.box(*bounds))
            self.assertIs(kept, layout)
            self.assertFalse(omitted)

    def test_crossover_retains_all_four_approaches_and_the_portal_tie(self):
        from outshine.architecture.transport.rail_itineraries import route_train
        from outshine.architecture.transport.rail_tunnels import _matching_formation

        graph, courses, _, _ = self._crossover_fixture(middle=False)
        mouth = (56, 0)
        nodes, lead = next(row for row in courses if row[1].coords[-1] == mouth)
        portal = SimpleNamespace(
            ground=nodes[-1],
            structure=RouteNode(mouth, ("rail", -1, "tunnel", "", False)),
            enter_modes={"rail"},
        )
        graph = replace(graph, portals=(portal,))
        continuous = tuple(surface_rail_lines(graph, metric, source_only=True))
        split = (
            shapely.LineString([(-56, 16), (56, 16)]),
            shapely.LineString([(-56, 0), (32 - BALLAST_WIDTH / 2, 0)]),
            shapely.LineString([mouth, (32, 0)]),
        )
        for routes in (continuous, split):
            with self.subTest(split=routes is split):
                tracks = plan_surface_rail(
                    (),
                    shapely.box(-61, -15, 61, 30),
                    lambda xy: 0.01 * xy[:, 0],
                    blocked=(),
                    routes=routes,
                    courses=courses,
                    graph=graph,
                )
                tie = _matching_formation(lead.reverse(), [bed for bed, _ in tracks])
                self.assertIsNotNone(tie)
                self.assertEqual(tie.approach.coords[0], mouth)
                shoulders = ballast_shoulders(
                    tracks,
                    [(bed, "rail ballast") for bed, _ in tracks],
                    shapely.box(-61, -15, 61, 30),
                )
                terminal = tracks[tie.formation][0]
                self.assertTrue(
                    shoulders[id(terminal)].footprint.contains(shapely.Point(mouth))
                )
                for start, end in (
                    ((-56, 0), mouth),
                    ((-56, 16), (56, 16)),
                    ((-56, 16), mouth),
                ):
                    route, _ = route_train(tracks, start, end)
                    reverse, _ = route_train(tracks, end, start)
                    self.assertAlmostEqual(route.length, reverse.length)
                    self.assertGreaterEqual(route.length, 112 - 1e-6)

    def test_two_turnout_crossover_builds_a_continuous_bed_without_a_diamond(self):
        fixture = self._crossover_fixture(middle=False)
        graph, courses, _, _ = fixture
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        self.assertEqual(layout.diamonds, ())
        self.assertEqual(len(layout.turnouts), 2)
        world = self._world(fixture, lambda xy: 0.01 * xy[:, 0])
        ballast = indexed_surface_elevations(world["rail ballast"])
        for turnout in layout.turnouts:
            axis = turnout.branch
            stations = np.linspace(0.2, axis.length - 0.2, 61)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
            self.assertTrue(np.isfinite(ballast(xy)).all())

    def test_crossover_levels_the_tracks_across_a_side_slope(self):
        fixture = self._crossover_fixture(middle=False)
        graph, courses, _, _ = fixture
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        self.assertEqual(len(layout.turnouts), 2)
        world = self._world(fixture, lambda xy: 0.025 * xy[:, 1])
        ballast = indexed_surface_elevations(world["rail ballast"])
        offset = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
        for turnout in layout.turnouts:
            axis = turnout.branch
            stations = np.linspace(0.1, axis.length - 0.1, 300)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
            normal = np.gradient(xy, axis=0)[:, ::-1] * [1, -1]
            delta = normal * (offset / np.linalg.norm(normal, axis=1)[:, None])
            left, right = ballast(xy + delta), ballast(xy - delta)
            self.assertTrue(np.isfinite([left, right]).all())
            self.assertLess(np.max(np.abs(left - right)), 0.001)
            self.assertGreater(np.ptp((left + right) / 2), 0.1)

    def test_requested_crossover_sets_both_turnouts_in_the_world_mesh(self):
        fixture = self._crossover_fixture(middle=False)
        graph, courses, _, _ = fixture
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        first, second = (turn.branch for turn in layout.turnouts)
        axis = shapely.LineString([*first.coords, *second.coords[-2::-1]])
        journey = (axis.coords[-1], axis.coords[0])
        world = self._world(fixture, lambda xy: 0.01 * xy[:, 0], journey=journey)
        check_rail_heads(world, axis)

    def test_diamond_does_not_allow_a_train_to_change_tracks(self):
        fixture = self._crossover_fixture()
        graph, courses, _, _ = fixture
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
        journey = (
            layout.turnouts[0].main.coords[0],
            layout.diamonds[0].axes[0].coords[-1],
        )
        with self.assertRaisesRegex(ValueError, "no continuous rail path"):
            self._world(fixture, lambda xy: np.zeros(len(xy)), journey=journey)
