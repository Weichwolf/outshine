import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.pavement_paint import painted_carriageway
from outshine.architecture.transport.rail_finish import RUNNING_BAND_M
from outshine.architecture.transport.rail_itineraries import route_street_tram
from outshine.architecture.transport.rail_parameters import TRAM_BED_WIDTH_M
from outshine.architecture.transport.rail_plaza_tracks import plaza_switch_surfaces
from outshine.architecture.transport.rail_turnouts import (
    TrackLayout,
    track_layout,
)
from outshine.architecture.transport.route_graph import RouteNode, route_graph
from outshine.architecture.transport.tram_curves import CHORD_ERROR_M, MINIMUM_RADIUS_M
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
    RAIL_HEAD_WIDTH_M,
    _turnout_aprons,
    street_tram_surfaces,
)
from outshine.architecture.transport.tram_switches import tram_exit_fitter, tram_layout
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import lattice
from outshine.world.mesh import assemble
from outshine.world.scene import SceneView
from outshine.world.view import CameraAnchor, camera_support


class StreetTramTests(unittest.TestCase):
    def setUp(self):
        self.extent = shapely.box(-12, -8, 12, 8)
        self.road = shapely.box(-2, -8, 2, 8)
        self.line = shapely.LineString(((-10, 0), (10, 0)))
        self.vertices, quads = lattice((-12, 0, 12), (-8, 0, 8), np.zeros((3, 3)))
        self.faces = terrain_triangles(quads)

    def surfaces(self, *decks):
        return street_tram_surfaces(
            (self.line,), self.extent, self.road, (), decks, self.vertices, self.faces
        )

    def test_short_spur_gap_or_overrun_forms_a_routable_switch_in_either_direction(
        self,
    ):
        domain = ("tram", 0, "", "", False)

        def course(start, end):
            return (
                RouteNode(start, domain),
                RouteNode(end, domain),
            ), shapely.LineString([start, end])

        graph = route_graph({})
        through = course((-20, 0), (20, 0))
        for tip, exit in [((-0.2, -0.02), (20, 2)), ((0.15, 0.2), (20, 3))]:
            for spur in (course(tip, exit), course(exit, tip)):
                layout = tram_layout(graph, (through, spur), ())
                self.assertEqual(len(layout.turnouts), 1)
                start = (-20, 0)
                settings = []
                for goal in [(20, 0), exit]:
                    path, setting = route_street_tram(layout, start, goal)
                    reverse, back = route_street_tram(layout, goal, start)
                    self.assertEqual(setting, back)
                    self.assertTrue(path.equals_exact(reverse.reverse(), 1e-7))
                    self.assertTrue(path.is_simple)
                    settings.append(setting)
                self.assertNotEqual(*settings)
        crossing = course((-0.2, -0.02), (20, 2))
        gap = course((5, -0.2), (20, -3))
        layout = tram_layout(graph, (through, crossing, gap), ())
        self.assertEqual(len(layout.turnouts), 1)
        self.assertIn(gap[1], layout.ordinary)
        for tip, exit in [
            ((-0.2, 0.02), (20, 2)),
            ((0, -0.02), (0, 20)),
            ((-2, -0.02), (20, 0.2)),
        ]:
            layout = tram_layout(graph, (through, course(tip, exit)), ())
            self.assertFalse(layout.turnouts)
            self.assertEqual(len(layout.ordinary), 2)

    def test_returning_siding_uses_a_compact_switch_beside_another_track(self):
        def course(*points):
            nodes = tuple(RouteNode(p, ("tram", 0, "", "", False)) for p in points)
            return nodes, shapely.LineString(points)

        trunk = course((-40, 0), (40, 0))
        siding = [(-1.5, -0.3), (10, 2), (30, 2), (40, 0)]
        neighbour = course((-10, -1.95), (-2.5, -1.95))
        lead = course((40, 0), (80, 0))
        graph = route_graph({})
        for points in (siding, siding[::-1]):
            layout = tram_layout(graph, (trunk, course(*points), neighbour, lead), ())
            self.assertEqual(len(layout.turnouts), 2)
            switch = layout.turnouts[0]
            self.assertIn(neighbour[1], layout.ordinary)
            for axis in (switch.main, switch.branch):
                path, _ = route_street_tram(
                    layout, (-20, 0), axis.interpolate(50).coords[0]
                )
                self.assertTrue(path.is_simple)
        separate = course(*siding[:-1], (40, 1))
        self.assertFalse(tram_layout(graph, (trunk, separate), ()).turnouts)

    def test_short_link_retains_both_rails_and_grooves(self):
        lines = tuple(
            shapely.LineString([(start, 0), (end, 0)])
            for start, end in ((-10, -0.6), (-0.6, 0.6), (0.6, 10))
        )
        surfaces = street_tram_surfaces(
            lines, self.extent, self.road, (), (), self.vertices, self.faces
        )
        for name in ("tram rail", "tram flangeway"):
            self.assertTrue(surfaces[name].equals(self.surfaces()[name]))

    def test_offset_rail_and_groove_follow_a_split_bend(self):
        approach = shapely.LineString([(-8, 0), (0, 0)])
        exit_track = shapely.LineString([(0, 0), (8, 0.7)])
        surfaces = street_tram_surfaces(
            (approach, exit_track),
            self.extent,
            self.road,
            (),
            (),
            self.vertices,
            self.faces,
        )
        course = shapely.LineString([(-8, 0), (0, 0), (8, 0.7)])
        for name, offset in (
            ("tram rail", RAIL_HEAD_SPACING_M / 2),
            (
                "tram flangeway",
                (RAIL_HEAD_SPACING_M - RAIL_HEAD_WIDTH_M - FLANGEWAY_WIDTH_M) / 2,
            ),
        ):
            outer = course.offset_curve(-offset)
            self.assertTrue(
                surfaces[name].covers(outer.intersection(shapely.box(-1, -1, 1, 1)))
            )

    def test_plaza_crossover_cuts_the_owned_rail_at_the_shared_flange(self):
        crossing = shapely.LineString([(0, -6), (0, 6)])
        formation = SimpleNamespace(
            centreline=np.asarray(self.line.coords),
            footprint=self.line.buffer(1.65, cap_style="flat"),
            gauge_m=1.435,
        )
        approach = SimpleNamespace(
            formation=formation, earthwork=SimpleNamespace(footprint=shapely.Polygon())
        )
        tags = {"class": "transit", "subclass": "light_rail", "service": "crossover"}
        surfaces, cuts = plaza_switch_surfaces(
            TrackLayout((self.line, crossing), ()),
            [(crossing, tags)],
            self.extent,
            {"owned": approach},
            self.extent,
            (),
            (),
            self.vertices,
            self.faces,
        )
        flange = shapely.Point(0.6945, 0.7535)
        self.assertTrue(cuts["owned"].covers(flange))
        self.assertTrue(surfaces["tram flangeway"].covers(flange))
        self.assertFalse(surfaces["tram rail"].covers(flange))
        self.assertFalse(cuts["owned"].covers(shapely.Point(5, 0.7535)))

    def test_a_mapped_plaza_edge_can_support_the_full_rail_bed(self):
        plaza = shapely.box(-7, -0.3, 7, 3)
        surface = street_tram_surfaces(
            (self.line,),
            self.extent,
            plaza,
            (),
            (),
            self.vertices,
            self.faces,
            centre_space=plaza,
        )
        for side in (-1, 1):
            self.assertTrue(
                surface["tram rail"].covers(
                    shapely.LineString([(-6, side * 0.7535), (6, side * 0.7535)])
                )
            )
            self.assertFalse(
                surface["tram rail"].covers(shapely.Point(8, side * 0.7535))
            )
        self.assertTrue(surface["tram slab"].covers(shapely.Point(0, -0.9)))
        self.assertTrue(surface["tram slab"].disjoint(shapely.Point(0, 0.4)))

    def test_adjacent_windows_reproduce_complete_track_across_oblique_seams(self):
        line = shapely.LineString([(-16, -6), (16, 6)])

        def build(window):
            return street_tram_surfaces(
                (line,), window, self.road, (), (), self.vertices, self.faces
            )

        whole = build(self.extent)
        windows = [shapely.box(a, -8, b, 8) for a, b in ((-12, 0), (0, 1), (1, 12))]
        parts = [build(window) for window in windows]
        for material, region in whole.items():
            with self.subTest(material=material):
                stitched = shapely.union_all([part[material] for part in parts])
                self.assertLess(stitched.symmetric_difference(region).area, 1e-4)
                self.assertTrue(region.intersects(self.extent.boundary))

    def test_physical_obstacle_at_window_edge_still_stops_the_track(self):
        line = shapely.LineString([(-16, 0), (16, 0)])
        obstacle = shapely.box(11, -2, 13, 2)
        surfaces = street_tram_surfaces(
            (line,), self.extent, self.road, (obstacle,), (), self.vertices, self.faces
        )
        for region in surfaces.values():
            self.assertAlmostEqual(region.bounds[2], 11 - TRAM_BED_WIDTH_M / 2)
            self.assertAlmostEqual(region.bounds[0], -12)

    def test_tracks_cross_asphalt_and_leave_clear_flange_spaces(self):
        surfaces = self.surfaces()
        rails = surfaces["tram rail"]
        flanges = surfaces["tram flangeway"]
        slab = surfaces["tram slab"]
        cross = shapely.LineString(((0, -2), (0, 2)))
        rail_positions = sorted(
            part.bounds[1::2] for part in shapely.get_parts(rails.intersection(cross))
        )
        self.assertEqual(len(rail_positions), 2)
        self.assertAlmostEqual(rail_positions[1][0] - rail_positions[0][1], 1.435)
        self.assertAlmostEqual(
            flanges.intersection(cross).length, 2 * FLANGEWAY_WIDTH_M
        )
        self.assertAlmostEqual(rails.intersection(flanges).area, 0)
        self.assertTrue(rails.covers(shapely.Point(5, 0.7535)))
        self.assertTrue(slab.covers(shapely.Point(5, 0)))
        self.assertAlmostEqual(slab.intersection(self.road).area, 0)

    def test_aprons_close_a_turnout_notch_but_keep_walks_and_parallel_verges(self):
        fork = shapely.Polygon(
            [(0, 0), (10, 0), (10, 4), (6, 4), (5, 2), (4, 4), (0, 4)]
        )
        tip = shapely.Point(5, 2.05)
        apron = _turnout_aprons(fork, ())
        self.assertTrue(apron.covers(tip))
        self.assertTrue(apron.covers(fork))
        self.assertFalse(apron.covers(shapely.Point(5, 3)))
        self.assertTrue(_turnout_aprons(fork, (tip.buffer(0.1),)).equals(fork))
        parallel = shapely.box(-10, 0, 10, 2).union(shapely.box(-10, 2.3, 10, 4))
        self.assertTrue(_turnout_aprons(parallel, ()).equals(parallel))

    def test_crossing_slab_carries_street_paint_without_changing_the_lane(self):
        source = SimpleNamespace(
            height=lambda xy: 0.02 * xy[:, 0],
            street_tram_lines=(self.line,),
            features=[
                (
                    "transportation",
                    shapely.LineString([(0, -14), (0, 14)]),
                    {"class": "minor", "surface": "paved"},
                ),
            ],
        )
        world = assemble(source, 12)
        road, indices = world.ground_pavement("road")
        self.assertTrue(
            shapely.union_all(shapely.polygons(road[indices, :2])).covers(
                shapely.Point(1, 0)
            )
        )
        world.architecture.ground_road_markings = (shapely.box(-0.08, -6, 0.08, 6),)
        finishes = {}
        for name, vertices, faces in world.material_surfaces():
            if name not in ("road", "tram slab", "pavement paint"):
                continue
            points = vertices[faces]
            np.testing.assert_allclose(points[..., 2], 0.02 * points[..., 0], atol=2e-6)
            finishes.setdefault(name, []).extend(shapely.polygons(points[..., :2]))
        slab = shapely.union_all(finishes["tram slab"])
        paint = shapely.union_all(finishes["pavement paint"])
        self.assertTrue(slab.covers(shapely.LineString([(0.1, 0), (8, 0)])))
        self.assertTrue(paint.covers(shapely.Point(0, 0)))
        self.assertLess(paint.intersection(slab).area, 1e-8)
        self.assertLess(
            shapely.union_all(finishes["road"]).intersection(slab).area, 1e-8
        )

    def test_tram_panel_cannot_repaint_a_deck_above_the_road(self):
        vertices = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0]])
        stacked = np.vstack((vertices + [0, 0, 6], vertices))
        faces = np.arange(6).reshape(-1, 3)
        draws = painted_carriageway(
            stacked,
            faces,
            [slice(1, 2)],
            (shapely.box(0, 0, 0.5, 1),),
            (shapely.box(-1, -1, 3, 3),),
        )
        for name, points, cells in draws:
            self.assertTrue(np.all(points[cells, 2] == (6 if name == "road" else 0)))

    def test_camera_on_tram_slab_preserves_explicit_and_lower_street_support(self):
        source = SimpleNamespace(
            height=lambda xy: 0.02 * xy[:, 0],
            street_tram_lines=(self.line,),
            features=[],
        )
        world = assemble(source, 12)
        anchor = CameraAnchor((5, 0), 0, False, None)
        height, material = camera_support(anchor, {}, 1.7, world)
        self.assertEqual(material, "tram slab")
        self.assertAlmostEqual(height, 1.8)
        with self.assertRaisesRegex(ValueError, "no walkable surface"):
            camera_support(anchor, {"id": "view", "support": "road"}, 1.7, world)
        v, f = world["tram slab"]
        below = {"road": (v - [0, 0, 6], f), "tram slab": (v, f)}
        height, material = camera_support(anchor, {}, 1.7, below)
        self.assertEqual(material, "road")
        self.assertAlmostEqual(height, -4.2)

    def test_embedded_rail_polish_keeps_the_sloped_track_across_asphalt(self):
        road = shapely.LineString([(0, -14), (0, 14)])
        source = SimpleNamespace(
            height=lambda xy: 0.02 * xy[:, 0],
            street_tram_lines=(self.line,),
            features=[("transportation", road, {"class": "minor", "surface": "paved"})],
        )
        world = assemble(source, 12)
        vertices, faces = world["rail head"]
        for height in (2, 30, 50):
            view = SimpleNamespace(local=world, eye=np.array([0, 0, height]), focal=500)
            areas = {}
            for name, points, cells in SceneView.local_material(
                view, "rail head", vertices, faces
            ):
                if name == "rail head":
                    continue
                triangles = points[cells]
                np.testing.assert_allclose(
                    triangles[:, :, 2],
                    RAIL_HEAD_RISE_M + 0.02 * triangles[:, :, 0],
                    atol=2e-6,
                )
                areas.setdefault(name, []).extend(shapely.polygons(triangles[:, :, :2]))
            panels = [p for layer in areas.values() for p in layer]
            footprint = world.support.embedded_rails.footprint
            self.assertAlmostEqual(sum(shapely.area(panels)), footprint.area, places=5)
            self.assertLess(
                shapely.union_all(panels).symmetric_difference(footprint).area, 1e-5
            )
            if height == 2:
                band = shapely.union_all(areas["rail running band"])
                for x in (0, 6):
                    cross = shapely.LineString([(x, -2), (x, 2)])
                    self.assertAlmostEqual(
                        band.intersection(cross).length, 2 * RUNNING_BAND_M
                    )
            if height == 50:
                self.assertEqual(set(areas), {"worn rail"})

    def test_tram_uses_lower_viaduct_space_only_with_clearance(self):
        footprint = shapely.box(-2, -5, 2, 5)
        routes = shapely.box(-3, -1.6, 3, 1.6)
        for height, supported in ((6.55, True), (6.4, False)):
            deck = SimpleNamespace(
                footprint=footprint,
                lower_routes=routes,
                height=lambda points, z=height: z,
            )
            rails = self.surfaces(deck)["tram rail"]
            self.assertEqual(rails.covers(shapely.Point(0, 0.7535)), supported)
            self.assertTrue(rails.covers(shapely.Point(6, 0.7535)))

    def test_crossing_rail_preserves_the_other_tracks_flange_space(self):
        crossing = shapely.LineString(((0, -6), (0, 6)))
        surfaces = street_tram_surfaces(
            (self.line, crossing),
            self.extent,
            self.road,
            (),
            (),
            self.vertices,
            self.faces,
        )
        location = shapely.Point(0.69, 0.7535)
        self.assertTrue(surfaces["tram flangeway"].contains(location))
        self.assertFalse(surfaces["tram rail"].covers(location))
        self.assertTrue(surfaces["tram rail"].contains(shapely.Point(0.61, 0.7535)))

    def test_compound_exit_preserves_end_tangents_and_protected_contacts(self):
        domain = ("tram", 0, "", "", False)
        for side in (-1, 1):
            bend = (4, 3 * side)
            end = (24, 3 * side)
            courses = [
                (
                    tuple(RouteNode(p, domain) for p in points),
                    shapely.LineString(points),
                )
                for points in [
                    [(-20, 0), (0, 0)],
                    [(0, 0), (25, 0)],
                    [end, bend, (0, 0)],
                ]
            ]
            graph = SimpleNamespace(contacts=(), portals=(), rail_layer_joins=())

            def branch(features=(), graph=graph, courses=courses):
                layout = track_layout(
                    courses,
                    TRAM_BED_WIDTH_M / 2,
                    fit_exit=tram_exit_fitter(graph, courses, features),
                )
                [switch] = layout.turnouts
                return switch.branch

            fitted = branch()
            xy = np.asarray(fitted.coords)
            self.assertEqual(tuple(xy[0]), (-20, 0))
            self.assertEqual(tuple(xy[-1]), end)
            np.testing.assert_allclose(xy[[1, -2], 1], [0, end[1]], atol=1e-8)
            vectors = np.diff(xy, axis=0)
            turns = np.diff(np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0])))
            self.assertLess(
                np.max(np.abs(turns)),
                2 * np.arccos(1 - CHORD_ERROR_M / MINIMUM_RADIUS_M) + 1e-5,
            )
            self.assertGreater(fitted.distance(shapely.Point(bend)), 0.1)
            obstacle = shapely.Point(bend).buffer(1)
            self.assertEqual(
                branch([("building", obstacle, {})]).distance(shapely.Point(bend)), 0
            )
            graph.contacts = (SimpleNamespace(rail=courses[2][0][1]),)
            self.assertEqual(branch().distance(shapely.Point(bend)), 0)

    def test_switch_fits_through_sampled_arc_unless_a_layer_contact_is_fixed(self):
        domain = ("tram", 0, "", "", False)
        graph = SimpleNamespace(contacts=(), portals=(), rail_layer_joins=(), paths=())
        nodes = tuple(RouteNode(p, domain) for p in [(0, 0), (4, 3), (26, 3)])
        samples = [(0, 0), (4, 3), (5, 3.25), (6, 3.3), (8, 3), (26, 3)]
        stem = np.array([(0.0, 0.0), (-20.0, 0.0)])
        for direction in (1, -1):
            course = (nodes[::direction], shapely.LineString(samples[::direction]))
            graph.paths = ()
            fit = tram_exit_fitter(graph, [course], ())
            path, _ = next(fit(0, stem, np.array(samples)))
            vectors = np.diff(path.coords, axis=0)
            turns = np.diff(np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0])))
            self.assertLess(
                max(abs(turns)),
                2 * np.arccos(1 - CHORD_ERROR_M / MINIMUM_RADIUS_M) + 1e-5,
            )
            raised = RouteNode(nodes[1].point, ("tram", 1, "", "", False))
            graph.paths = (
                SimpleNamespace(
                    attributes=SimpleNamespace(domain=raised.domain), nodes=(raised,)
                ),
            )
            fit = tram_exit_fitter(graph, [course], ())
            self.assertFalse(list(fit(0, stem, np.array(samples))))

    def test_outer_bend_keeps_the_other_layer_contact_in_both_directions(self):
        domain = ("tram", 0, "", "", False)
        pin = (25, 3)
        other = RouteNode(pin, ("tram", 1, "", "", False))
        raised = SimpleNamespace(
            attributes=SimpleNamespace(domain=other.domain), nodes=(other,)
        )
        graph = SimpleNamespace(
            contacts=(), portals=(), rail_layer_joins=(), paths=(raised,)
        )
        for direction in [1, -1]:
            courses = [
                (
                    tuple(RouteNode(p, domain) for p in points),
                    shapely.LineString(points),
                )
                for points in [
                    [(-20, 0), (0, 0)],
                    [(0, 0), (36, 0)],
                    [(0, 0), (4, 3), pin, (33, 8)][::direction],
                ]
            ]

            def route(features=(), courses=courses):
                fit = tram_exit_fitter(graph, courses, features)
                [turn] = track_layout(
                    courses, TRAM_BED_WIDTH_M / 2, fit_exit=fit
                ).turnouts
                return turn.branch

            line = route()
            self.assertIn(pin, list(line.coords))
            self.assertEqual(line.coords[-1], (33, 8))
            xy = np.array(line.coords)
            vectors = np.diff(xy, axis=0)
            angle = np.diff(np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0])))
            self.assertLess(
                np.max(abs(angle)),
                2 * np.arccos(1 - CHORD_ERROR_M / MINIMUM_RADIUS_M) + 1e-5,
            )
            blocked = route([("water", shapely.Point(pin).buffer(0.5), {})])
            self.assertNotEqual(line, blocked)
            self.assertGreater(blocked.distance(shapely.Point(4, 3)), 0.1)

    def test_three_arm_turnout_provides_two_switch_positions(self):
        domain = ("tram", 0, "", "", False)
        pivot = RouteNode((0, 0), domain)
        far_ends = [(-17, 0), (17, 0), (14, 10)]
        courses = [
            ((pivot, RouteNode(end, domain)), shapely.LineString(((0, 0), end)))
            for end in far_ends
        ]
        formation = track_layout(courses, TRAM_BED_WIDTH_M / 2)
        [switch] = formation.turnouts
        extent = shapely.box(-21, -8, 21, 14)
        for choice in (switch.main, switch.branch):
            ends = choice.coords[0], choice.coords[-1]
            journey = route_street_tram(formation, *ends)
            self.assertEqual(journey[0], choice)
            reverse, positions = route_street_tram(formation, *ends[::-1])
            self.assertEqual(positions, journey[1])
            self.assertEqual(reverse, choice.reverse())
            surfaces = street_tram_surfaces(
                formation,
                extent,
                extent,
                (),
                (),
                self.vertices,
                self.faces,
                journey=journey,
            )
            heads = surfaces["tram rail"]
            flangeways = surfaces["tram flangeway"]
            self.assertFalse(heads.buffer(-1e-6).intersects(flangeways.buffer(-1e-6)))
            groove_offset = (
                RAIL_HEAD_SPACING_M / 2 - (RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M) / 2
            )
            for side in (-1, 1):
                groove = shapely.offset_curve(choice, side * groove_offset)
                self.assertTrue(flangeways.buffer(1e-6).covers(groove))
                running = shapely.offset_curve(choice, side * RAIL_HEAD_SPACING_M / 2)
                tread = running.buffer(RAIL_HEAD_WIDTH_M / 2 - 0.001, cap_style="flat")
                self.assertTrue(heads.buffer(1e-6).covers(tread))

        node = RouteNode((0, 0), domain, cut=((0, 0),))
        (_, end), line = courses[-1]
        self.assertEqual(
            track_layout(
                (*courses[:-1], ((node, end), line)), TRAM_BED_WIDTH_M / 2
            ).turnouts,
            (),
        )

    def test_street_journey_requires_connected_and_unobstructed_tracks(self):
        layout = TrackLayout((self.line,), ())
        with self.assertRaisesRegex(ValueError, "no continuous"):
            route_street_tram(layout, (-10, 0), (10, 2))
        journey = route_street_tram(layout, (-10, 0), (10, 0))
        with self.assertRaisesRegex(ValueError, "usable track"):
            street_tram_surfaces(
                layout,
                self.extent,
                self.road,
                (shapely.box(-1, -2, 1, 2),),
                (),
                self.vertices,
                self.faces,
                journey=journey,
            )

    def test_rounded_excavation_rim_keeps_the_bridge_track_open(self):
        deck = shapely.box(-12, -3, 0, 3)
        cut = shapely.box(-2, -2, 1e-6, 2)
        track = shapely.LineString([(0, 0), (10, 0)])
        layout = TrackLayout((track,), ())
        surfaces = street_tram_surfaces(
            layout,
            self.extent,
            self.road,
            (deck, cut),
            (),
            self.vertices,
            self.faces,
            water_tracks=((SimpleNamespace(footprint=deck), self.line),),
            journey=route_street_tram(layout, (0, 0), (10, 0)),
        )
        for sign in (-1, 1):
            head = track.offset_curve(sign * RAIL_HEAD_SPACING_M / 2)
            self.assertTrue(surfaces["tram rail"].covers(head.interpolate(0.01)))

    def test_bridge_track_cannot_bypass_a_blocked_bank(self):
        deck = shapely.box(-12, -3, 0, 3)
        track = shapely.LineString([(0, 0), (10, 0)])
        layout = TrackLayout((track,), ())
        pier = shapely.box(0.35, 0.5, 0.65, 1)
        with self.assertRaisesRegex(ValueError, "usable track"):
            street_tram_surfaces(
                layout,
                self.extent,
                self.road,
                (deck, pier),
                (),
                self.vertices,
                self.faces,
                water_tracks=((SimpleNamespace(footprint=deck), self.line),),
                journey=route_street_tram(layout, (0, 0), (10, 0)),
            )

    def test_selected_crossing_carries_both_treads_without_closing_active_grooves(self):
        skew = shapely.LineString([(-10, -3), (10, 3)])
        layout = TrackLayout((self.line, skew), ())
        for selected in layout.axes:
            for path in (selected, selected.reverse()):
                journey = route_street_tram(layout, *path.coords)
                surfaces = street_tram_surfaces(
                    layout,
                    self.extent,
                    self.road,
                    (),
                    (),
                    self.vertices,
                    self.faces,
                    journey=journey,
                )
                for side in (-1, 1):
                    head = path.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
                    slot = head.offset_curve(
                        -side * (RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M) / 2
                    )
                    for axis, material, width in (
                        (head, "tram rail", RAIL_HEAD_WIDTH_M),
                        (slot, "tram flangeway", FLANGEWAY_WIDTH_M),
                    ):
                        strip = axis.buffer(width / 2 - 1e-6, cap_style="flat")
                        self.assertTrue(surfaces[material].buffer(1e-6).covers(strip))

    def test_stop_inside_skew_crossing_sets_both_heads_in_either_direction(self):
        skew = shapely.LineString([(-10, -3), (10, 3)])
        layout = TrackLayout((self.line, skew), ())
        for stops in (((-9, 0), (0.2, 0)), ((0.2, 0), (-9, 0))):
            path, positions = route_street_tram(layout, *stops)
            np.testing.assert_allclose(path.coords, stops)
            surfaces = street_tram_surfaces(
                layout,
                self.extent,
                self.road,
                (),
                (),
                self.vertices,
                self.faces,
                journey=(path, positions),
            )
            for side in (-1, 1):
                head = self.line.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
                slot = head.offset_curve(
                    -side * (RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M) / 2
                )
                self.assertTrue(surfaces["tram rail"].covers(head))
                self.assertTrue(surfaces["tram flangeway"].covers(slot))

    def test_terminal_crossing_does_not_set_the_adjacent_tracks_grooves(self):
        layout = TrackLayout(
            (self.line, *(shapely.LineString([(x, -6), (x, 6)]) for x in (0, 2.5))),
            (),
        )
        surfaces = street_tram_surfaces(
            layout,
            self.extent,
            self.road,
            (),
            (),
            self.vertices,
            self.faces,
            journey=route_street_tram(layout, (-9, 0), (0, 0)),
        )
        for side in (-1, 1):
            y = side * RAIL_HEAD_SPACING_M / 2
            self.assertTrue(
                surfaces["tram rail"].covers(shapely.LineString([(-1, y), (1, y)]))
            )
        offset = (RAIL_HEAD_SPACING_M - RAIL_HEAD_WIDTH_M - FLANGEWAY_WIDTH_M) / 2
        for x in (2.5 - offset, 2.5 + offset):
            groove = shapely.LineString([(x, -1), (x, 1)])
            self.assertTrue(surfaces["tram flangeway"].covers(groove))

    def test_short_journey_leaves_next_crossing_unset(self):
        layout = TrackLayout(
            (self.line, *(shapely.LineString([(x, -6), (x, 6)]) for x in (-5, 5))),
            (),
        )

        def surfaces(journey):
            return street_tram_surfaces(
                layout,
                self.extent,
                self.road,
                (),
                (),
                self.vertices,
                self.faces,
                journey=journey,
            )

        original = surfaces(None)
        active = surfaces(route_street_tram(layout, (-9, 0), (3.5, 0)))
        for material in ("tram rail", "tram flangeway"):
            changes = original[material].symmetric_difference(
                active[material], grid_size=1e-6
            )
            self.assertGreater(changes.area, 0)
            self.assertTrue(shapely.box(-6, -1, -4, 1).covers(changes))

    def test_mid_block_stops_do_not_connect_crossing_tracks(self):
        transverse = shapely.LineString([(0, -12), (0, 12)])
        layout = TrackLayout((self.line, transverse), ())
        path, _ = route_street_tram(layout, (6, 0), (-3, 0))
        self.assertAlmostEqual(path.length, 9)
        self.assertEqual(path.coords[0], (6, 0))
        self.assertEqual(path.coords[-1], (-3, 0))
        with self.assertRaisesRegex(ValueError, "no continuous"):
            route_street_tram(layout, (6, 0), (0, 5))

    def test_consecutive_turnouts_meet_on_the_same_track_section(self):
        domain = ("tram", 0, "", "", False)
        junctions = [(0, 0), (24, 0)]
        spans = [
            [(-20, 0), junctions[0]],
            [junctions[0], (12, 0), junctions[1]],
            [junctions[1], (44, 0)],
            [junctions[0], (18, 4)],
            [junctions[1], (6, -4)],
        ]
        courses = [
            (
                (RouteNode(knots[0], domain), RouteNode(knots[-1], domain)),
                shapely.LineString(knots),
            )
            for knots in spans
        ]
        layout = track_layout(courses, TRAM_BED_WIDTH_M / 2)
        self.assertEqual(len(layout.turnouts), 2)
        self.assertEqual(layout.ordinary, ())
        path, positions = route_street_tram(layout, (-20, 0), (44, 0))
        self.assertEqual(positions, (False, False))
        self.assertAlmostEqual(path.length, 64)
        section, settings = route_street_tram(layout, (-11, 0), (31, 0))
        self.assertEqual(positions, settings)
        self.assertAlmostEqual(section.length, 42)
        extent = shapely.box(-22, -6, 46, 6)
        surfaces = street_tram_surfaces(
            layout, extent, extent, (), (), self.vertices, self.faces
        )
        shared = shapely.intersection(layout.turnouts[0].main, layout.turnouts[1].main)
        self.assertEqual(shared.geom_type, "Point")
        head = RAIL_HEAD_SPACING_M / 2
        for side in (-1, 1):
            across_join = shapely.LineString(
                [(shared.x - 0.1, side * head), (shared.x + 0.1, side * head)]
            )
            self.assertTrue(surfaces["tram rail"].covers(across_join))
