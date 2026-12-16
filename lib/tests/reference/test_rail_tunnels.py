import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.bridges import guard_segments
from outshine.architecture.transport.deck_rail_tunnels import (
    DeckPortalSite,
    RailDeckPort,
    _outlined_ports,
    plan_deck_tunnels,
)
from outshine.architecture.transport.elevated_rail import (
    ElevatedRailDeck,
    draw_elevated_rail,
)
from outshine.architecture.transport.passage_pavement import (
    MAXIMUM_GRADE,
    GroundSections,
    PavementProfile,
)
from outshine.architecture.transport.rail_ballast import (
    RailBallastAnchor,
    RailBoreConnection,
    fit_connected_rail_ballast,
)
from outshine.architecture.transport.rail_bore_junctions import RailJunctionBore
from outshine.architecture.transport.rail_crossing_approaches import (
    draw_crossing_approach,
    fit_crossing_approach,
)
from outshine.architecture.transport.rail_cut_crossings import (
    ServiceSpur,
    draw_cut_crossing,
    fit_cut_crossing,
    fit_under_cut_crossings,
)
from outshine.architecture.transport.rail_cutting_sites import (
    RailCuttingFloor,
    RailCuttingSite,
)
from outshine.architecture.transport.rail_design import (
    DEFAULT_RAIL_DESIGN,
    index_rail_designs,
    rail_designs_by_way,
)
from outshine.architecture.transport.rail_gallery import draw_gallery, fit_rail_gallery
from outshine.architecture.transport.rail_hardware import RailRecipe
from outshine.architecture.transport.rail_network import deck_tracks, route_rail_network
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from outshine.architecture.transport.rail_plazas import draw_rail_plaza
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.rail_through_cut import (
    RailBoreTie,
    fit_through_rail_cut,
)
from outshine.architecture.transport.rail_tunnel_floor import fit_context_floor
from outshine.architecture.transport.rail_tunnels import (
    RailTunnel,
    _track_hardware,
    draw_rail_tunnel,
    plan_rail_tunnels,
    rail_tunnel_clearance,
)
from outshine.architecture.transport.rail_turnouts import TrackLayout
from outshine.architecture.transport.road_tunnels import (
    LINING_DEPTH,
    TerrainTunnel,
    fit_floor,
    prepare_tunnel,
    tunnel_surface,
)
from outshine.architecture.transport.route_graph import RouteNode, route_graph
from outshine.architecture.transport.shared_rail import fit_rail_bed
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.architecture.transport.viaduct_tracks import ViaductTrack
from outshine.architecture.transport.viaducts import Viaduct, draw_viaduct, fit_viaduct
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import terrain_grid
from outshine.world.mesh import assemble
from outshine.world.view import support_height

from lib.tests.fixtures.infrastructure.rail_vehicle import check_rail_heads
from lib.tests.reference.test_pedestrian_tunnels import metric
from lib.tests.reference.test_route_graph import WEST, layer, way


class RailTunnelTest(unittest.TestCase):
    def test_light_rail_descent_carries_its_span_above_road_and_walk(self):
        route = shapely.LineString([(0, 0), (460, 0)])
        road = shapely.LineString([(70, -20), (70, 20)])
        after_plaza = shapely.LineString([(410, -20), (410, 20)])
        walk = shapely.LineString([(103, -20), (103, 20)])
        along = shapely.LineString([(103, 0), (174, 0)])
        port = RailDeckPort(
            RailRecipe(), np.zeros(2), np.array([1.0, 0.0]), 4.6, 0.0, owner=1
        )
        height = lambda xy: np.zeros(len(xy))
        vertices, _ = terrain_grid(SimpleNamespace(height=height), 135)
        paved = (
            (road, {"class": "tertiary"}),
            (walk, {"class": "path", "subclass": "footway"}),
            (along, {"class": "path", "subclass": "footway"}),
            (route, {"class": "service", "access": "no"}),
            (
                shapely.box(175, -10, 450, 10).difference(
                    shapely.box(310, 0.65, 330, 11)
                ),
                {"class": "path", "subclass": "pedestrian"},
            ),
            (after_plaza, {"class": "tertiary"}),
        )
        fit = fit_crossing_approach(
            route, port, vertices, height, 290, paved, shapely.Polygon()
        )
        self.assertIsNotNone(fit)
        self.assertAlmostEqual(fit.formation.surface.mesh.vertices[0, 2], 4.6)
        self.assertAlmostEqual(fit.landing.surface.mesh.vertices[-1, 2], BALLAST_DEPTH)
        obstructions = shapely.union_all([shape for shape, _ in fit.crossings])
        self.assertFalse(
            fit.formation.replaced_road.intersects(obstructions.buffer(-0.01))
        )
        self.assertTrue(any(bent.crosshead is not None for bent in fit.supports))
        self.assertTrue(
            all(
                not pier.intersects(obstructions)
                for bent in fit.supports
                for pier in bent.columns
            )
        )
        meshes = MeshBuffers()
        draw_crossing_approach(meshes, fit, shapely.box(-10, -30, 460, 30))
        for x, clearance in ((70, 4.8), (103, 2.7)):
            self.assertGreaterEqual(
                support_height(meshes["bridge deck"], (x, 0)).min(), clearance - 1e-5
            )
        self.assertIsNotNone(fit.plaza)
        plaza = fit.plaza
        self.assertFalse(plaza.pavement.footprint.intersects(after_plaza))
        np.testing.assert_array_equal(
            plaza.trackbed[0], fit.landing.surface.mesh.vertices[-2:]
        )
        pavement = plaza.pavement.surface.mesh
        ground = pavement.vertices.copy()
        ground[:, 2] = 0
        draw_rail_plaza(meshes, ground, pavement.triangles, plaza)
        for sign in (-1, 1):
            head_y = sign * RAIL_HEAD_SPACING_M / 2
            x = plaza.pavement.centreline[0, 0]
            rail = indexed_surface_elevations(meshes["rail head"])
            cuts = rail(np.array([[x - 0.005, head_y], [x + 0.005, head_y]]))
            self.assertTrue(np.isfinite(cuts).all())
            paving = support_height(meshes["paving"], (350, 1.2)).max()
            head = rail(np.array([[350, head_y]]))[0]
            groove_y = sign * (RailRecipe().gauge_m - FLANGEWAY_WIDTH_M) / 2
            groove = support_height(meshes["tram flangeway"], (350, groove_y)).max()
            self.assertAlmostEqual(head - paving, RAIL_HEAD_RISE_M)
            self.assertAlmostEqual(paving - groove, FLANGEWAY_DEPTH_M)
        blocked = shapely.box(45, -5, 55, 5)
        self.assertIsNone(
            fit_crossing_approach(route, port, vertices, height, 290, paved, blocked)
        )

    def test_light_rail_gallery_matches_both_decks_and_clears_its_plinth(self):
        start = RailDeckPort(
            RailRecipe(),
            np.array([0.0, 0.0]),
            np.array([0.96, -0.28]),
            7.0,
            0.006,
            owner=17,
            crossfall=0.01,
            seat_offset_m=-0.1,
        )
        end = RailDeckPort(
            start.track,
            np.array([96.0, 0.0]),
            np.array([-0.9, -np.sqrt(0.19)]),
            5.8,
            0.0,
            owner=18,
        )
        source = shapely.LineString([start.point, end.point])
        foundation = shapely.box(0, -6, 96, 6)
        scene = shapely.box(-10, -12, 106, 12)
        clear = shapely.Polygon()
        gallery = fit_rail_gallery(source, start, end, {foundation: 1.0}, clear, scene)
        self.assertIsNotNone(gallery)
        self.assertEqual(gallery.enclosures, (foundation,))
        self.assertTrue(gallery.bore.openings.is_empty)
        ports = dict(gallery.gallery_portals)
        self.assertEqual(set(ports), {17, 18})
        clearance = rail_tunnel_clearance([gallery])
        for port in (start, end):
            face = np.array([[-0.4, 0, 1], [0.4, 0, 1], [0, 0, 2]])
            for distance, intersects in ((1, True), (6, False)):
                xy = port.point - distance * port.tangent
                self.assertEqual(
                    clearance.intersects_surface(
                        face + np.r_[xy, port.elevation], [[0, 1, 2]]
                    ),
                    intersects,
                )
        deck = shapely.box(-15, -8, 0, 8)
        guards = tuple(guard_segments(deck, None, (ports[17],), None))
        self.assertFalse(
            shapely.union_all(guards).intersects(
                shapely.LineString([(0, -1.5), (0, 1.5)])
            )
        )
        self.assertTrue(shapely.union_all(guards).intersects(shapely.Point(0, 6)))
        points = gallery.bore.points
        np.testing.assert_allclose(
            points[[0, -1], 1, :],
            [
                [-0.096, 0.028, start.elevation - 0.1 * start.grade],
                [96, 0, end.elevation],
            ],
            atol=1e-6,
        )
        self.assertAlmostEqual(points[0, 2, 2] - points[0, 0, 2], 0.01 * BALLAST_WIDTH)
        meshes = MeshBuffers()
        draw_gallery(meshes, gallery)
        middle = points[len(points) // 2, 1]
        roof = support_height(meshes["bridge deck"], middle[:2])
        self.assertAlmostEqual(
            roof[roof > middle[2]].min() - middle[2], RAIL_BORE_CLEARANCE_M
        )
        self.assertIn("rail head", meshes)
        # The seat is visible even though the outer side of its skew portal
        # extends beyond the window. Keep the fitted alignment and crop the mesh.
        window = shapely.box(-0.2, -12, 106, 12)
        partial = fit_rail_gallery(source, start, end, {foundation: 1.0}, clear, window)
        self.assertEqual(partial.clip_bounds, window.bounds)
        np.testing.assert_array_equal(partial.bore.points, points)
        clipped = MeshBuffers()
        draw_gallery(clipped, partial)
        self.assertEqual(set(clipped), set(meshes))
        for vertices, _ in clipped.values():
            self.assertGreaterEqual(np.min(np.asarray(vertices)[:, 0]), -0.2)
        self.assertAlmostEqual(np.min(np.asarray(clipped["rail head"][0])[:, 0]), -0.2)
        self.assertIsNone(
            fit_rail_gallery(
                source,
                start,
                end,
                {foundation: 1.0},
                clear,
                shapely.box(1, -12, 106, 12),
            )
        )
        obstruction = shapely.box(40, -3, 43, 3)
        self.assertIsNone(
            fit_rail_gallery(source, start, end, {foundation: 1.0}, obstruction, scene)
        )
        self.assertIsNone(
            fit_rail_gallery(source, start, end, {foundation: 7.0}, clear, scene)
        )

    def test_light_rail_reaches_a_distinct_layer_port_on_an_outlined_road_deck(self):
        layer_one = shapely.LineString([(-110, 0), (-20, 0)])
        layer_two = shapely.LineString([(-20, 0), (0, 7)])
        public = shapely.LineString([(-110, -7), (0, -7)])
        lower = shapely.LineString([(-60, -20), (-60, 20)])
        outline = shapely.box(-114, -12, 4, 13)
        extent = shapely.box(-120, -25, 15, 25)
        bridge = {"brunnel": "bridge"}
        service = bridge | {"class": "service", "layer": 1}
        transit = bridge | {"class": "transit", "subclass": "light_rail"}
        common = (
            (public, service),
            (layer_one, transit | {"layer": 1}),
            (layer_two, transit | {"layer": 2}),
        )
        height = lambda xy: 0.035 * xy[:, 0]
        supports = ((lower, {"class": "secondary"}),)
        water = shapely.Polygon()
        deck = fit_viaduct(
            outline, 1, (*common, (layer_one, service)), supports, water, height
        )
        self.assertEqual(deck.tracks, ())
        service_bend = shapely.reverse(layer_two)
        deck = fit_viaduct(
            outline,
            1,
            (
                *common,
                (layer_one, service | {"access": "no"}),
                (service_bend, service | {"access": "no", "layer": 2}),
            ),
            supports,
            water,
            height,
        )
        [track] = deck.tracks
        point = np.array(layer_two.coords[-1])
        inward = layer_two.coords[0] - point
        inward /= np.linalg.norm(inward)
        join = SimpleNamespace(
            bridge=SimpleNamespace(domain=("light_rail", 2, "bridge", "", False))
        )
        [port] = _outlined_ports(join, point, inward, (deck,), extent)
        self.assertAlmostEqual(port.elevation, deck.height(point) + BALLAST_DEPTH)
        tip = shapely.box(-0.3, -25, 15, 25)
        [edge_port] = _outlined_ports(join, point, inward, (deck,), tip)
        self.assertAlmostEqual(edge_port.seat_offset_m, port.seat_offset_m)
        self.assertAlmostEqual(edge_port.elevation, port.elevation)
        self.assertEqual(track.terminal_layer(point, deck.outline_layer), 2)
        self.assertFalse(
            tuple(
                _outlined_ports(
                    SimpleNamespace(
                        bridge=SimpleNamespace(
                            domain=("light_rail", 1, "bridge", "", False)
                        )
                    ),
                    point,
                    inward,
                    (deck,),
                    extent,
                )
            )
        )
        self.assertIn(id(service_bend), deck.carriageways)
        self.assertTrue(deck.lane_space.covers(shapely.Point(-60, -7)))
        meshes = MeshBuffers()
        draw_viaduct(meshes, deck, height, extent=extent)
        heads = indexed_surface_elevations(meshes["rail head"])
        half_pitch = track.recipe.gauge_m / 2 + RAIL_HEAD_WIDTH_M / 2
        self.assertTrue(
            np.isfinite(heads([[-60, -half_pitch], [-60, half_pitch]])).all()
        )
        self.assertTrue(support_height(meshes["road"], (-60, -7)).size)

    def test_subway_bore_ties_two_decks_across_a_mapped_crossover(self):
        subway = {"class": "transit", "subclass": "subway", "gauge": "1432"}
        graph = route_graph(
            {
                WEST: layer(
                    way(
                        1,
                        [(18, 64), (32, 64)],
                        subway | {"brunnel": "bridge", "layer": 2},
                    ),
                    way(
                        2,
                        [(32, 64), (64, 64), (96, 64)],
                        subway | {"brunnel": "tunnel", "layer": -1},
                    ),
                    way(
                        3,
                        [(96, 64), (113, 64)],
                        subway | {"brunnel": "bridge", "layer": 3},
                    ),
                    way(
                        4,
                        [(64, 64), (74, 68)],
                        subway
                        | {"brunnel": "tunnel", "layer": -1, "service": "crossover"},
                    ),
                    extent=128,
                )
            }
        )

        def project(lon, lat):
            return metric(lon, lat) * 4

        def terrain(xy):
            return np.clip(128 - np.abs(xy[:, 0]), 0, 40) * 0.55

        extent = shapely.box(-260, -260, 260, 260)
        left = shapely.LineString([(-184, 0), (-128, 0)])
        right = shapely.LineString([(128, 0), (196, 0)])
        recipe = RailRecipe(gauge_m=1.432)
        left_area, right_area = (
            line.buffer(2.2, cap_style="flat") for line in (left, right)
        )
        empty = shapely.Polygon()
        deck = Viaduct(
            left_area,
            empty,
            2,
            frozenset(),
            empty,
            np.zeros(2),
            np.array([1.0, 0.0]),
            56,
            1,
            0,
            tracks=(ViaductTrack(left, recipe),),
        )
        receiving = ElevatedRailDeck(
            right_area,
            (right,),
            (right,),
            (),
            np.array([1.0, 0.0]),
            3.5,
            "subway",
            ((3, right_area),),
            track_recipes=(recipe,),
        )
        vertices, _ = terrain_grid(SimpleNamespace(height=terrain), 260)
        [product] = plan_deck_tunnels(
            graph,
            project,
            (deck,),
            extent,
            (),
            (),
            vertices,
            terrain,
            elevated_decks=(receiving,),
        ).tunnels
        spans = tuple(deck_tracks([deck], [receiving], extent))
        self.assertEqual(len(spans), 2)
        self.assertEqual(product.gauge_m, recipe.gauge_m)
        axis, _, _ = route_rail_network(
            [], [product], left.coords[0], right.coords[-1], spans=spans
        )
        self.assertAlmostEqual(axis.length, 380)
        meshes = MeshBuffers()
        draw_viaduct(meshes, deck, terrain, extent=extent)
        draw_rail_tunnel(meshes, product, terrain)
        draw_elevated_rail(meshes, receiving, terrain, {}, {}, extent=extent)
        check_rail_heads(meshes, axis, spacing=recipe.gauge_m + RAIL_HEAD_WIDTH_M)
        bore = product.bore
        self.assertFalse(bore.buried_end)
        np.testing.assert_allclose(
            bore.points[[0, -1], 0, 2], np.array([1, 3.5]) + BALLAST_DEPTH, atol=1e-6
        )
        self.assertGreater(bore.covered[0], 0)
        self.assertLess(bore.covered[-1], len(bore.points) - 1)
        self.assertGreaterEqual(len(product.hardware), 2)

    def test_subway_bore_keeps_the_bridge_gauge_and_ends_under_cover(self):
        subway = {"class": "transit", "subclass": "subway", "gauge": "1432"}
        graph = route_graph(
            {
                WEST: layer(
                    way(
                        1,
                        [(44, 64), (64, 64)],
                        subway | {"brunnel": "bridge", "layer": 2},
                    ),
                    way(
                        2,
                        [(64, 64), (126, 64)],
                        subway | {"brunnel": "tunnel", "layer": -1},
                    ),
                    extent=128,
                )
            }
        )

        def project(lon, lat):
            return metric(lon, lat) * 4

        def terrain(xy):
            return np.clip(xy[:, 0], 0, 40) * 0.5

        extent = shapely.box(-260, -260, 260, 260)
        footprint = shapely.box(-80, -3, 0, 3)
        route = shapely.LineString([(-80, 0), (0, 0)])
        empty = shapely.Polygon()
        deck = Viaduct(
            footprint,
            empty,
            2,
            frozenset(),
            empty,
            np.zeros(2),
            np.array([1, 0]),
            80,
            0,
            -0.002,
            tracks=(ViaductTrack(route, RailRecipe(gauge_m=1.432)),),
        )
        vertices, _ = terrain_grid(SimpleNamespace(height=terrain), 260)
        road = shapely.box(50, -10, 57, 10)
        [product] = plan_deck_tunnels(
            graph, project, (deck,), extent, (road,), (), vertices, terrain
        ).tunnels
        bore = product.bore
        self.assertAlmostEqual(bore.points[0, :, 2].min(), BALLAST_DEPTH)
        self.assertAlmostEqual(bore.clearance, RAIL_BORE_CLEARANCE_M)
        self.assertTrue(bore.buried_end)
        self.assertEqual(bore.covered[-1], len(bore.points) - 1)
        self.assertTrue(bore.openings.disjoint(road))
        _, xyz, triangles = product.hardware[0]
        sample = indexed_surface_elevations((xyz, triangles))
        self.assertTrue(
            np.isfinite(sample(np.array([[25, (1.432 + 0.072) / 2]]))).all()
        )
        sealed = replace(graph, rail_tunnel_joints=())
        self.assertFalse(
            plan_deck_tunnels(
                sealed, project, (deck,), extent, (road,), (), vertices, terrain
            ).tunnels
        )

        def rising_ground(xy):
            return np.maximum(xy[:, 0], 0) * 0.055

        higher_deck = replace(deck, elevation=6.6, grade=-0.01)
        vertices, _ = terrain_grid(SimpleNamespace(height=rising_ground), 260)
        crossing = shapely.box(175, -10, 182, 10)
        [late] = plan_deck_tunnels(
            graph,
            project,
            (higher_deck,),
            extent,
            (crossing,),
            (),
            vertices,
            rising_ground,
        ).tunnels
        bore = late.bore
        running_bed = bore.points[:, 0, 2]
        x = bore.points[:, 0, 0]
        self.assertAlmostEqual(running_bed[0], 6.6 + BALLAST_DEPTH)
        self.assertAlmostEqual(np.diff(running_bed)[0] / np.diff(x)[0], -0.01, places=5)
        first, last = bore.covered
        self.assertGreater(x[first], 125)
        self.assertLess(x[first], crossing.bounds[0])
        self.assertEqual(last, len(x) - 1)
        self.assertTrue(bore.openings.disjoint(crossing))
        air = rising_ground(bore.points[first:, 0, :2]) - running_bed[first:]
        self.assertTrue(np.all(air >= bore.clearance + LINING_DEPTH - 1e-6))
        too_early = shapely.box(60, -10, 67, 10)
        self.assertFalse(
            plan_deck_tunnels(
                graph,
                project,
                (higher_deck,),
                extent,
                (too_early,),
                (),
                vertices,
                rising_ground,
            ).tunnels
        )

    def test_rail_deck_and_tunnel_lower_together_below_a_protected_path(self):
        subway = {"class": "transit", "subclass": "subway"}
        graph = route_graph(
            {
                WEST: layer(
                    way(
                        1,
                        [(48, 64), (64, 64)],
                        subway | {"brunnel": "bridge", "layer": 3},
                    ),
                    way(
                        2,
                        [(64, 64), (122, 64)],
                        subway | {"brunnel": "tunnel", "layer": -1},
                    ),
                    extent=128,
                )
            }
        )

        def project(lon, lat):
            return metric(lon, lat) * 4

        def height(xy):
            return np.interp(xy[:, 0], [-10, 0, 8, 30], [0, 3, 6, 19])

        empty = shapely.Polygon()
        extent = shapely.box(-100, -100, 100, 100)
        footway = shapely.box(9, -8, 10, 8)
        line = shapely.LineString([(-64, 0), (0, 0)])
        footprint = line.buffer(2.2, cap_style="flat")
        deck = ElevatedRailDeck(
            footprint,
            (line,),
            (line,),
            (),
            np.array([1.0, 0.0]),
            5.0,
            "subway",
            ((3, footprint),),
            minimum_elevation=0.5,
        )
        vertices, quads = terrain_grid(SimpleNamespace(height=height), 100)
        site = DeckPortalSite(terrain_triangles(quads), empty, footway)
        args = (graph, project, (), extent, (footway,), (), vertices, height)
        plan = plan_deck_tunnels(*args, elevated_decks=(deck,), site=site)
        [tunnel] = plan.tunnels
        lowered, cut = plan.revisions[id(deck)]
        self.assertLess(lowered.elevation, deck.elevation)
        self.assertGreaterEqual(lowered.elevation, deck.minimum_elevation)
        self.assertAlmostEqual(
            tunnel.bore.points[0, 0, 2], lowered.elevation + BALLAST_DEPTH
        )
        self.assertGreater(cut.area, 0.0)
        self.assertTrue(cut.disjoint(footway))
        self.assertTrue(tunnel.bore.openings.disjoint(footway))
        blocked = replace(site, protected=footway.union(footprint))
        self.assertFalse(
            plan_deck_tunnels(*args, elevated_decks=(deck,), site=blocked).tunnels
        )

    def test_mapped_profile_keeps_the_same_gauge_through_the_bore_and_open_ends(self):
        scene = self._scene((64,), 8)
        profile = {
            "ways": [1, 2, 3],
            "gauge_mm": 1067,
            "maximum_bore_grade": 1 / 33,
            "references": ["Track design record"],
        }
        scene.rail_design_for = index_rail_designs(
            rail_designs_by_way([profile]), scene.transport_graph, scene.metric
        )
        world = assemble(scene, 61)
        self.assertEqual(len(world.architecture.rail_tunnels), 1)
        self.assertEqual(world.architecture.rail_tunnels[0].gauge_m, 1.067)
        heads = indexed_surface_elevations(world["rail head"])
        for offset in (-1, 1):
            x = np.linspace(-52, 52, 209)
            fitted = np.full_like(x, offset * (1.067 + 0.072) / 2)
            standard = np.full_like(x, offset * (1.435 + 0.072) / 2)
            self.assertTrue(np.isfinite(heads(np.c_[x, fitted])).all())
            self.assertTrue(np.isneginf(heads(np.c_[x, standard])).all())

        scene.rail_design_for = index_rail_designs(
            rail_designs_by_way([profile | {"ways": [2]}]),
            scene.transport_graph,
            scene.metric,
        )
        self.assertFalse(assemble(scene, 61).architecture.rail_tunnels)

    def test_long_bore_profile_reaches_both_ties_without_exceeding_facet_grade(self):
        station = np.linspace(0, 8688, 4975)
        centre = np.c_[station, 15 * np.tanh((station - 40) / 16)]
        sections = centre[:, None, :] + [[0, -1.5], [0, 1.5]]
        points = sections.reshape(-1, 2)
        index = 2 * np.arange(len(station) - 1)[:, None]
        faces = (index + [0, 1, 3, 0, 3, 2]).reshape(-1, 3)
        prior = np.linspace(-444.3, -182.4, len(station))
        pavement = PavementProfile(
            points,
            faces,
            np.repeat(np.arange(len(station)), 2),
            np.zeros(len(points)),
            prior,
        )
        section = SimpleNamespace(station=station, sections=sections, pavement=pavement)
        grades = (0.03, -0.03)
        self.assertIsNone(
            fit_context_floor(section, grades, grade=0.03, grade_change=0.002)
        )

        heights = fit_context_floor(section, grades, grade=1 / 33, grade_change=0.002)
        np.testing.assert_array_equal(heights[[0, -1]], prior[[0, -1]])
        steps = np.diff(station)
        slopes = np.diff(heights) / steps
        np.testing.assert_allclose(slopes[[0, -1]], grades, atol=1e-9)
        self.assertLessEqual(abs(np.diff(slopes) / steps[1:]).max(), 0.002 + 1e-9)
        panels, gains, offsets = pavement.longitudinal_grade_terms(section)
        self.assertLessEqual(
            abs(gains * np.diff(heights)[panels] + offsets).max(), 1 / 33 + 1e-9
        )

    def _scene(
        self,
        tracks,
        peak,
        *,
        beside=None,
        lateral_scale=1.0,
        west_bridge=None,
        east_join=None,
        road_x=64,
    ):
        rail = {"class": "rail", "subclass": "rail"}
        tunnel = {"brunnel": "tunnel", "layer": -1}
        ways = []
        for i, y in enumerate(tracks):
            ways.extend(
                [
                    way(1 + 3 * i, [(9, y), (31, y)], rail),
                    way(2 + 3 * i, [(31, y), (97, y)], rail | tunnel),
                    way(3 + 3 * i, [(97, y), east_join or (119, y)], rail),
                ]
            )
        ways.append(way(7, [(road_x, 10), (road_x, 118)], {"class": "secondary"}))
        if beside is not None:
            ways.append(way(8, beside, rail))
        if west_bridge is not None:
            ways.append(way(9, west_bridge, rail | {"brunnel": "bridge", "layer": 1}))
        graph = route_graph({WEST: layer(*ways, extent=128)})

        def project(lon, lat):
            return metric(lon, lat) * [1, lateral_scale]

        courses = tuple(surface_rail_courses(graph, project))
        return SimpleNamespace(
            height=lambda xy: peak * np.maximum(0, 1 - np.abs(xy[:, 0]) / 29),
            metric=project,
            transport_graph=graph,
            surface_rail_courses=courses,
            surface_rail_lines=tuple(line for _, line in courses),
            features=[
                (
                    "transportation",
                    shapely.LineString(
                        (np.asarray(entry["geometry"]["coordinates"]) - 64)
                        * [1, -lateral_scale]
                    ),
                    entry["properties"],
                )
                for entry in ways
            ],
        )

    def _crop_rail_graph(self, scene):
        scene.rail_context_graph = graph = scene.transport_graph
        tunnels = tuple(
            path for path in graph.paths if path.attributes.domain[2] == "tunnel"
        )
        scene.transport_graph = replace(graph, paths=tunnels, portals=())
        scene.surface_rail_courses = ()
        scene.surface_rail_lines = ()

    def test_parallel_bores_connect_their_own_rail_approaches_under_a_road(self):
        meshes = assemble(self._scene((60, 68), 8), 61)
        first, second = meshes.architecture.rail_tunnels
        self.assertFalse(first.bore.footprint.intersects(second.bore.footprint))
        self.assertFalse(first.replaced_formations & second.replaced_formations)
        floor = indexed_surface_elevations(meshes["rail ballast"])
        x = np.linspace(-54, 54, 217)
        for tunnel in (first, second):
            caps = tunnel.bore.points[[0, -1]]
            widths = np.linalg.norm(caps[:, 0, :2] - caps[:, -1, :2], axis=1)
            np.testing.assert_allclose(widths, BALLAST_WIDTH)
        for y in (-4, 4):
            z = floor(np.column_stack((x, np.full_like(x, y))))
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(
                np.abs(np.diff(z)).max() / 0.5, MAXIMUM_RAIL_GRADE + 1e-6
            )
            top = support_height(meshes["bridge deck"], (0, y)).min()
            self.assertAlmostEqual(top - z[len(x) // 2], RAIL_BORE_CLEARANCE_M)
            self.assertGreater(support_height(meshes["road"], (0, y)).min(), top)
            for head in (-0.75, 0.75):
                self.assertTrue(support_height(meshes["rail head"], (0, y + head)).size)

    def test_crop_inside_a_mapped_bore_preserves_the_tracks_without_end_caps(self):
        scene = self._scene((64,), 8)
        radius = 25
        self._crop_rail_graph(scene)
        world = assemble(scene, radius)
        [tunnel] = world.architecture.rail_tunnels
        self.assertEqual(tunnel.bore.footprint.bounds[::2], (-radius, radius))
        self.assertGreater(abs(tunnel.bore.points[0, 1, 0]), radius)
        self.assertGreater(abs(tunnel.bore.points[-1, 1, 0]), radius)

        x = np.linspace(-24.99, 24.99, 101)
        ballast = indexed_surface_elevations(world["rail ballast"])(np.c_[x, x * 0])
        self.assertTrue(np.isfinite(ballast).all())
        for offset in (-0.75, 0.75):
            heads = indexed_surface_elevations(world["rail head"])(
                np.c_[x, x * 0 + offset]
            )
            self.assertTrue(np.all(heads > ballast))
        for material in ("rail head", "rail sleeper", "rail ballast", "bridge deck"):
            xy = np.asarray(world[material][0])[:, :2]
            self.assertTrue(np.all(abs(xy) <= radius))
        vertices, faces = world["retaining wall"]
        x = np.asarray(vertices)[faces, 0]
        self.assertFalse(np.isclose(abs(x), radius).all(axis=1).any())

        scene.covered_height = lambda xy: np.full(len(xy), np.nan)
        self.assertEqual(assemble(scene, radius).architecture.rail_tunnels, ())

    def test_separate_bores_can_converge_on_the_same_approach_outside_the_scene(self):
        scene = self._scene((60, 68), 8, east_join=(122, 64))
        self._crop_rail_graph(scene)
        world = assemble(scene, 25)
        first, second = world.architecture.rail_tunnels
        self.assertFalse(first.bore.footprint.intersects(second.bore.footprint))
        x = np.linspace(-24.9, 24.9, 101)
        ballast = indexed_surface_elevations(world["rail ballast"])
        for y in (-4, 4):
            self.assertTrue(np.isfinite(ballast(np.c_[x, np.full_like(x, y)])).all())

    def test_offscreen_tunnel_grade_continues_across_layers_and_a_mapped_switch(self):
        scene = self._scene((64,), 4.8)
        rail = {"class": "rail", "subclass": "rail"}
        tunnel = rail | {"brunnel": "tunnel", "layer": -1}
        scene.transport_graph = route_graph(
            {
                WEST: layer(
                    way(1, [(9, 64), (31, 64)], rail),
                    way(2, [(31, 64), (64, 64)], tunnel),
                    way(3, [(97, 64), (102, 64), (124, 64)], rail),
                    way(4, [(102, 64), (119, 69)], rail | {"service": "siding"}),
                    way(5, [(64, 64), (97, 64)], tunnel | {"layer": -2}),
                    extent=128,
                )
            }
        )
        self._crop_rail_graph(scene)
        world = assemble(scene, 25)
        [product] = world.architecture.rail_tunnels
        self.assertGreater(product.bore.points[:, :, 0].max(), 55)
        ballast = indexed_surface_elevations(world["rail ballast"])([(0, 0)])[0]
        roof = indexed_surface_elevations(world["bridge deck"])([(0, 0)])[0]
        self.assertAlmostEqual(roof - ballast, RAIL_BORE_CLEARANCE_M)

        rail = indexed_surface_elevations(world["rail head"])
        x = np.linspace(-1, 1, 41)
        for side in (-1, 1):
            y = np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)
            heads = rail(np.c_[x, y])
            self.assertTrue(np.isfinite(heads).all())
            self.assertLessEqual(
                np.max(abs(np.diff(heads) / np.diff(x))), MAXIMUM_RAIL_GRADE + 1e-6
            )

    def _open_cut_scene(self):
        scene = self._scene((64,), 8)
        rail = {"class": "rail", "subclass": "rail"}
        scene.transport_graph = route_graph(
            {
                WEST: layer(
                    way(1, [(9, 64), (31, 64)], rail),
                    way(2, [(31, 64), (52, 64)], rail | {"layer": -1}),
                    way(
                        3,
                        [(52, 64), (76, 64)],
                        rail | {"brunnel": "tunnel", "layer": -2},
                    ),
                    extent=128,
                )
            }
        )
        scene.surface_rail_courses = tuple(
            surface_rail_courses(scene.transport_graph, scene.metric)
        )
        scene.surface_rail_lines = tuple(line for _, line in scene.surface_rail_courses)
        return scene

    def test_open_cut_connects_surface_rail_to_a_covered_bore(self):
        scene = self._open_cut_scene()
        world = assemble(scene, 61)
        [product] = world.architecture.rail_tunnels
        self.assertEqual(len(scene.transport_graph.rail_cut_links), 2)
        self.assertTrue(product.bore.buried_end)
        self.assertTrue(product.bore.openings.covers(shapely.Point(-20, 0)))
        self.assertTrue(product.covered_footprint.covers(shapely.Point(0, 0)))
        rail = indexed_surface_elevations(world["rail head"])
        x = np.linspace(-54.9, 11.9, 669)
        for side in (-1, 1):
            y = np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)
            head = rail(np.c_[x, y])
            self.assertTrue(np.isfinite(head).all())
            self.assertLessEqual(
                np.max(abs(np.diff(head) / np.diff(x))), MAXIMUM_RAIL_GRADE + 1e-6
            )
        ballast = indexed_surface_elevations(world["rail ballast"])([(0, 0)])[0]
        roof = indexed_surface_elevations(world["bridge deck"])([(0, 0)])[0]
        self.assertAlmostEqual(roof - ballast, RAIL_BORE_CLEARANCE_M)

        small = assemble(scene, 42)
        [same_cut] = small.architecture.rail_tunnels
        self.assertEqual(same_cut.bore.covered, product.bore.covered)
        samples = np.column_stack((np.linspace(-19, 10, 117), np.zeros(117)))
        np.testing.assert_allclose(
            indexed_surface_elevations(small["rail ballast"])(samples),
            indexed_surface_elevations(world["rail ballast"])(samples),
            atol=1e-7,
            rtol=0,
        )

    def test_two_bores_keep_the_cut_between_them_open(self):
        rail = {"class": "rail", "subclass": "rail"}
        tunnel = rail | {"brunnel": "tunnel", "layer": -1}
        definitions = (
            (22, 31, rail),
            (31, 55, tunnel),
            (55, 73, rail | {"layer": -2}),
            (73, 97, tunnel),
            (97, 106, rail),
        )
        graph = route_graph(
            {
                WEST: layer(
                    *(
                        way(i, [(a, 64), (b, 64)], tags)
                        for i, (a, b, tags) in enumerate(definitions, 1)
                    ),
                    extent=128,
                ),
            }
        )

        def project(lon, lat):
            return 3 * metric(lon, lat)

        def height(xy):
            x = abs(xy[:, 0])
            cover = np.minimum(
                np.clip((x - 20) / 5, 0, 1), np.clip((110 - x) / 9, 0, 1)
            )
            return 8 * cover - 2 * np.clip((20 - x) / 10, 0, 1)

        courses = tuple(surface_rail_courses(graph, project))
        scene = SimpleNamespace(
            features=[
                (
                    "transportation",
                    shapely.LineString([(3 * (a - 64), 0), (3 * (b - 64), 0)]),
                    tags,
                )
                for a, b, tags in definitions
            ],
            height=height,
            metric=project,
            transport_graph=graph,
            surface_rail_courses=courses,
            surface_rail_lines=tuple(line for _, line in courses),
            optimize_bridge_surfaces=False,
        )
        floors = []
        for radius in (135, 70):
            world = assemble(scene, radius)
            (track,) = world.architecture.rail_tunnels
            self.assertEqual(len(track.bore.cover), 2)
            self.assertTrue(track.bore.openings.covers(shapely.Point(0, 0)))
            roof = indexed_surface_elevations(world["bridge deck"])
            floor = indexed_surface_elevations(world["rail ballast"])
            probes = [(-50, 0), (0, 0), (50, 0)]
            self.assertTrue(np.isneginf(roof(probes)[1]))
            np.testing.assert_allclose(
                (roof(probes) - floor(probes))[[0, 2]],
                RAIL_BORE_CLEARANCE_M,
                atol=1e-6,
            )
            heads = indexed_surface_elevations(world["rail head"])
            stations = np.linspace(-60, 60, 481)
            floors.append(floor(np.c_[stations, np.zeros_like(stations)]))
            for side in (-1, 1):
                elevations = heads(
                    np.c_[
                        stations, np.full_like(stations, side * RAIL_HEAD_SPACING_M / 2)
                    ]
                )
                self.assertTrue(np.isfinite(elevations).all())
                self.assertLessEqual(
                    abs(np.diff(elevations) / np.diff(stations)).max(),
                    MAXIMUM_RAIL_GRADE + 1e-6,
                )
        np.testing.assert_allclose(*floors, atol=1e-6, rtol=0)
        scene.height = lambda xy: np.zeros(len(xy))
        self.assertFalse(assemble(scene, 135).architecture.rail_tunnels)

    def test_lower_cut_preserves_clearance_below_a_fitted_upper_cut(self):
        def site(level, points, identifier):
            domain = ("rail", level, "", "", False)
            return RailCuttingSite(
                shapely.LineString(points),
                tuple(RouteNode(point, domain) for point in points),
                (None, None),
                (frozenset({(WEST, identifier)}),),
            )

        lower = site(-3, ((-20, 0), (20, 0)), 1)
        upper = site(-2, ((-5, 3), (5, 3)), 2)
        bounds = shapely.box(-5, 1, 5, 5)
        floor = np.array([[[-5, 5, -1], [-5, 1, -1]], [[5, 5, -1], [5, 1, -1]]])
        other = RailTunnel(
            TerrainTunnel(
                bounds,
                bounds,
                floor,
                np.array([[0, 1, 2], [1, 3, 2]]),
                None,
                RAIL_BORE_CLEARANCE_M,
            ),
            (),
            frozenset(),
            cutting_floor=RailCuttingFloor(upper, bounds),
        )
        half = RAIL_BORE_WIDTH_M / 2
        ties = tuple(
            RailBoreTie(-5.1, shapely.LineString([(end, -half), (end, half)]))
            for end in (-90, 90)
        )
        bores = (
            shapely.LineString([(-20, 0), (-90, 0)]),
            shapely.LineString([(20, 0), (90, 0)]),
        )
        extent = shapely.box(-100, -10, 100, 10)
        empty = shapely.Polygon()

        def height(xy):
            return np.zeros(len(xy))

        self.assertIsNone(
            fit_through_rail_cut(
                lower, bores, ties, extent, empty, bounds, height, DEFAULT_RAIL_DESIGN
            )
        )
        product = fit_through_rail_cut(
            lower,
            bores,
            ties,
            extent,
            empty,
            empty,
            height,
            DEFAULT_RAIL_DESIGN,
            overhead=(other,),
        )
        self.assertIsNotNone(product)
        contact = product.bore.footprint.intersection(bounds)
        self.assertGreater(contact.area, 0)
        self.assertLess(contact.difference(product.covered_footprint).area, 1e-6)
        fitted = Mesh(product.bore.points.reshape(-1, 3), product.bore.faces)
        existing = Mesh(floor.reshape(-1, 3), other.bore.faces)
        xy, proposed, previous = surface_overlay(fitted, existing, contact)
        available = face_height(existing, previous, xy) - face_height(
            fitted, proposed, xy
        )
        self.assertGreaterEqual(
            float(available.min()), RAIL_BORE_CLEARANCE_M + LINING_DEPTH - 1e-7
        )
        self.assertTrue(product.bore.openings.covers(shapely.Point(-15, 0)))
        self.assertTrue(product.bore.buried_start and product.bore.buried_end)

    def test_open_rail_cut_can_pass_below_a_verified_building_roof(self):
        host = shapely.box(-25, -4, -15, 4)
        tags = {"roof:shape": "flat", "render_min_height": 0}
        low = self._open_cut_scene()
        low.features.append(("building", host, tags | {"render_height": 1.0}))
        self.assertEqual(assemble(low, 61).architecture.rail_tunnels, ())

        scene = self._open_cut_scene()
        scene.features.append(("building", host, tags | {"render_height": 6.5}))
        world = assemble(scene, 61)
        [tunnel] = world.architecture.rail_tunnels
        self.assertEqual(tunnel.enclosures, (host,))
        self.assertEqual(tunnel.portal_enclosures, ())
        self.assertNotIn("tunnel concrete", world)
        self.assertTrue(tunnel.bore.openings.covers(shapely.Point(-20, 0)))
        floor = indexed_surface_elevations(world["rail ballast"])([[-25, 0]])[0]
        vertices, faces = world["foundation"]
        panels = np.asarray(vertices)[faces]
        front = panels[np.isclose(panels[:, :, 0], -25).all(axis=1), :, 1:]
        wall = shapely.union_all(shapely.polygons(front))
        self.assertFalse(shapely.intersects_xy(wall, 0, floor + 1.7))
        self.assertTrue(shapely.intersects_xy(wall, 3, floor + 1.7))

    def test_service_spur_bridges_an_open_rail_cut_before_its_buried_mouth(self):
        def height(xy):
            return 8 * np.clip((xy[:, 0] - 12) / 28, 0, 1) + np.minimum(
                0, (xy[:, 1] + 25) * 0.06
            )

        vertices, quads = terrain_grid(SimpleNamespace(height=height), 120)
        lattice = vertices, terrain_triangles(quads)
        ground = GroundSections(vertices, quads, height, ())
        index = shapely.STRtree(shapely.polygons(vertices[lattice[1], :2]))
        rail = shapely.LineString([(-30, 0), (98, 0)])
        road = shapely.LineString([(0, -63), (0, 8)])
        footprint = route_area(road, 3.4)
        spur = ServiceSpur(road, np.array([0, -75]), 3.4, "road", footprint)
        empty = shapely.Polygon()

        def opening(axis):
            return prepare_tunnel(
                axis,
                RAIL_BORE_WIDTH_M,
                (26, axis.length),
                shapely.box(-120, -120, 120, 120),
                footprint,
                empty,
                index,
                ground,
                height,
                lattice,
                rail_floor=True,
                approach_width=BALLAST_WIDTH,
                buried_end=True,
                require_midpoint_cover=False,
            )

        first = SimpleNamespace(elevation=0.0, grade=0.0)
        last = SimpleNamespace(elevation=0.0, grade=0.0)
        bore, crossing = fit_cut_crossing(
            opening(rail),
            rail,
            70,
            first,
            last,
            MAXIMUM_RAIL_GRADE,
            (),
            (spur,),
            vertices,
            height,
            footprint,
            empty,
        )
        self.assertTrue(bore.openings.covers(shapely.Point(0, 0)))
        self.assertAlmostEqual(bore.points[0, 0, 2], first.elevation)
        self.assertAlmostEqual(bore.points[-1, 0, 2], last.elevation)
        side = 5
        parallel = opening(shapely.transform(rail, lambda xy: xy + [0, side]))
        neighbour = fit_under_cut_crossings(
            parallel, 70, first, last, MAXIMUM_RAIL_GRADE, (), footprint, (crossing,)
        )
        self.assertTrue(neighbour.openings.covers(shapely.Point(0, side)))
        meshes = MeshBuffers()
        draw_cut_crossing(
            meshes, crossing, bore.openings.union(neighbour.openings), height
        )
        road_surface = indexed_surface_elevations(meshes["road"])
        self.assertAlmostEqual(
            road_surface([[0, -63]])[0], height(np.array([[0, -63]]))[0]
        )
        soffit = indexed_surface_elevations(meshes["bridge deck"])
        x, y = np.meshgrid(np.linspace(-1.6, 1.6, 17), np.linspace(-1.9, 1.9, 19))
        for tunnel, centre in ((bore, 0), (neighbour, side)):
            ballast = indexed_surface_elevations(
                (tunnel.points.reshape(-1, 3), tunnel.faces[:, ::-1])
            )
            xy = np.c_[x.ravel(), y.ravel() + centre]
            self.assertGreaterEqual(
                np.min(soffit(xy) - ballast(xy)), RAIL_BORE_CLEARANCE_M - 1e-6
            )
        self.assertTrue(meshes["bridge metal"][1])

    def _through_cut_scene(
        self, scale, origin=0, *, branch=False, branch_end=(98, 49), branch_layer=-2
    ):
        scene = self._open_cut_scene()
        project = scene.metric
        scene.metric = lambda lon, lat: project(lon, lat) * scale - [origin, 0]
        scene.features = []
        rail = {"class": "rail", "subclass": "rail"}
        buried = rail | {"brunnel": "tunnel", "layer": -2}
        main = [(52, 64), (83, 64), (105, 64)] if branch else [(52, 64), (105, 64)]
        branches = (
            (
                way(
                    5,
                    [(83, 64), branch_end],
                    buried | {"service": "yard", "layer": branch_layer},
                ),
            )
            if branch
            else ()
        )
        scene.transport_graph = route_graph(
            {
                WEST: layer(
                    way(1, [(9, 64), (31, 64)], rail),
                    way(2, [(31, 64), (52, 64)], rail | {"layer": -1}),
                    way(3, main, buried),
                    way(4, [(105, 64), (119, 64)], rail),
                    *branches,
                    extent=128,
                )
            }
        )
        scene.surface_rail_courses = tuple(
            surface_rail_courses(scene.transport_graph, scene.metric)
        )
        scene.surface_rail_lines = tuple(line for _, line in scene.surface_rail_courses)
        return scene

    @staticmethod
    def _turnout_terrain(xy):
        return 10 * np.minimum(
            np.clip((xy[:, 0] + 160) / 60, 0, 1),
            np.clip((250 - xy[:, 0]) / 60, 0, 1),
        )

    def test_buried_turnout_connects_three_bores_with_aligned_port_sections(self):
        scene = self._through_cut_scene((6, 1), branch=True)
        scene.height = self._turnout_terrain
        self.assert_tunnel_turnout_contacts(assemble(scene, 350))

    def test_journey_sets_a_buried_switch_across_three_portals(self):
        scene = self._through_cut_scene((6, 1), branch=True)
        scene.height = self._turnout_terrain
        tunnels = assemble(scene, 350).architecture.rail_tunnels
        endpoints = [
            point
            for tunnel in tunnels
            if not isinstance(tunnel.bore, RailJunctionBore)
            for point in tunnel.bore.points[[0, -1]][:, [0, -1], :2].mean(axis=1)
        ]
        start = min(endpoints, key=lambda point: point[0])
        branch = max(endpoints, key=lambda point: point[1])
        scene.rail_route = (branch, start)
        axis, _, _ = route_rail_network([], tunnels, *scene.rail_route)
        world = assemble(scene, 350)
        check_rail_heads(world, axis)

        wrong_gauge = tuple(
            replace(t, gauge_m=1.067) if isinstance(t.bore, RailJunctionBore) else t
            for t in tunnels
        )
        with self.assertRaisesRegex(ValueError, "no continuous"):
            route_rail_network([], wrong_gauge, *scene.rail_route)

    def assert_tunnel_turnout_contacts(self, world):
        tunnels = world.architecture.rail_tunnels
        [room] = [
            product.bore
            for product in tunnels
            if isinstance(product.bore, RailJunctionBore)
        ]
        floor = indexed_surface_elevations(world["rail ballast"])
        roof = indexed_surface_elevations(world["bridge deck"])
        for port in room.ports:
            contacts = [
                points
                for product in tunnels
                if product.bore is not room
                for points in product.bore.points[[0, -1]]
                if port.hausdorff_distance(shapely.LineString(points[[0, -1], :2]))
                < 2e-6
            ]
            [edge] = contacts
            np.testing.assert_allclose(edge[:, 2], room.points[0, 2], atol=1e-7, rtol=0)
            point = np.asarray(port.interpolate(0.5, normalized=True).coords[0])
            normal = np.diff(np.asarray(port.coords), axis=0)[0][::-1]
            normal = normal / np.linalg.norm(normal) * 0.025
            probes = np.stack((point - normal, point + normal))
            np.testing.assert_allclose(
                roof(probes) - floor(probes), RAIL_BORE_CLEARANCE_M, atol=1e-6, rtol=0
            )

    def test_buried_turnout_fits_the_branch_tagged_at_a_different_layer(self):
        scene = self._through_cut_scene(
            (6, 2), branch=True, branch_end=(98, 60), branch_layer=-3
        )
        scene.height = self._turnout_terrain
        (join,) = scene.transport_graph.rail_layer_joins
        self.assertEqual((join.lower.domain[1], join.upper.domain[1]), (-3, -2))
        self.assert_tunnel_turnout_contacts(assemble(scene, 350))

    def test_buried_turnout_preserves_the_entry_cut_if_an_arm_lacks_cover(self):
        scene = self._through_cut_scene((6, 1), branch=True)
        scene.height = lambda xy: (
            self._turnout_terrain(xy)
            - 15 * ((xy[:, 0] > 165) & (xy[:, 0] < 185) & (xy[:, 1] > 6))
        )
        [entry] = assemble(scene, 350).architecture.rail_tunnels
        self.assertTrue(entry.bore.openings.covers(shapely.Point(-200, 0)))
        self.assertTrue(entry.bore.buried_end)

    def test_turnout_opens_where_the_two_mapped_portals_share_a_cut(self):
        rail = {"class": "rail", "subclass": "rail"}
        tunnel = rail | {"brunnel": "tunnel", "layer": -2}
        graph = route_graph(
            {
                WEST: layer(
                    way(1, [(5, 64), (22, 64)], rail),
                    way(2, [(22, 64), (49, 64)], rail | {"layer": -1}),
                    way(3, [(49, 64), (80, 64)], tunnel),
                    way(4, [(80, 64), (85, 64)], tunnel),
                    way(5, [(80, 64), (84, 65)], tunnel),
                    way(6, [(85, 64), (123, 64)], rail),
                    way(7, [(84, 65), (116, 73)], rail),
                    extent=128,
                ),
            }
        )

        def project(lon, lat):
            return metric(lon, lat) * [4, 2]

        def height(xy):
            x = xy[:, 0]
            return 5 * np.minimum(
                np.clip((x + 85) / 33, 0, 1), np.clip((155 - x) / 75, 0, 1)
            )

        courses = tuple(surface_rail_courses(graph, project))
        scene = SimpleNamespace(
            features=[],
            height=height,
            metric=project,
            transport_graph=graph,
            surface_rail_courses=courses,
            surface_rail_lines=tuple(line for _, line in courses),
            optimize_bridge_surfaces=False,
        )
        profiles = []
        for radius in (245, 130):
            world = assemble(scene, radius)
            (room, entry, *exits) = world.architecture.rail_tunnels
            self.assertIsNotNone(room.bore.partial_roof)
            self.assertEqual(len(exits), 2)
            self.assertLess(room.bore.openings.area, room.bore.footprint.area)
            self.assertGreater(room.bore.openings.area, 0)
            roof = indexed_surface_elevations(world["bridge deck"])
            for port, departure in zip(room.bore.ports[1:], exits, strict=True):
                arc = departure.bore.points
                edge = shapely.LineString(arc[0, [0, -1], :2])
                self.assertLess(port.hausdorff_distance(edge), 2e-6)
                np.testing.assert_allclose(
                    arc[0, :, 2], room.bore.points[0, 2], atol=1e-7
                )
                self.assertTrue(np.isneginf(roof([port.centroid.coords[0]])[0]))
                profiles.append(arc.copy())
            seam = shapely.LineString(entry.bore.points[-1, [0, -1], :2])
            self.assertLess(room.bore.ports[0].hausdorff_distance(seam), 2e-6)
        np.testing.assert_allclose(profiles[0], profiles[2], atol=1e-6, rtol=0)
        np.testing.assert_allclose(profiles[1], profiles[3], atol=1e-6, rtol=0)

    def test_buried_handoff_joins_a_mapped_cut_to_the_far_surface_portal(self):
        scene = self._through_cut_scene((6, 1))
        scene.height = self._turnout_terrain
        world = assemble(scene, 350)
        near, far = world.architecture.rail_tunnels
        np.testing.assert_allclose(
            near.bore.points[-1, [0, -1]],
            far.bore.points[-1, [-1, 0]],
            atol=1e-7,
            rtol=0,
        )
        self.assertGreater(far.bore.points[0, 0, 0], 300)
        x = np.linspace(121, 129, 81)
        for crop in (world, assemble(scene, 150)):
            rail = indexed_surface_elevations(crop["rail head"])
            for side in (-1, 1):
                head = rail(np.c_[x, np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)])
                self.assertTrue(np.isfinite(head).all())
                self.assertLessEqual(np.max(abs(np.diff(head) / np.diff(x))), 1e-5)
            xy = np.c_[x, np.zeros_like(x)]
            roof = indexed_surface_elevations(crop["bridge deck"])(xy)
            ballast = indexed_surface_elevations(crop["rail ballast"])(xy)
            np.testing.assert_allclose(
                roof - ballast, RAIL_BORE_CLEARANCE_M, atol=1e-7, rtol=0
            )

    def test_buried_reach_survives_a_blocked_far_portal(self):
        scene = self._through_cut_scene((12, 1), origin=460)
        scene.height = lambda xy: (
            10
            * np.minimum(
                np.clip((xy[:, 0] + 730) / 60, 0, 1),
                np.clip((20 - xy[:, 0]) / 60, 0, 1),
            )
        )
        connected = assemble(scene, 240)
        reference, portal = connected.architecture.rail_tunnels
        np.testing.assert_allclose(
            reference.bore.points[-1, [0, -1]],
            portal.bore.points[-1, [-1, 0]],
            atol=1e-7,
            rtol=0,
        )
        scene.rail_tunnel_height = scene.height
        scene.height = lambda xy: (
            scene.rail_tunnel_height(xy)
            + np.clip((35 - abs(xy[:, 0] + 205)) / 25, 0, 1)
        )
        road = shapely.LineString([(25, -65), (25, 65)])
        scene.features.append(("transportation", road, {"class": "service"}))
        world = assemble(scene, 240)
        [interior] = world.architecture.rail_tunnels
        self.assertTrue(interior.bore.buried_start and interior.bore.buried_end)
        self.assertTrue(interior.bore.openings.is_empty)
        self.assertTrue(interior.bore.footprint.disjoint(road))
        np.testing.assert_array_equal(interior.bore.points, reference.bore.points)
        stations = np.linspace(-220, -166, 541)
        rail = indexed_surface_elevations(world["rail head"])
        for side in (-1, 1):
            xy = np.c_[stations, np.full_like(stations, side * RAIL_HEAD_SPACING_M / 2)]
            head = rail(xy)
            self.assertTrue(np.isfinite(head).all())
            self.assertLessEqual(
                np.max(abs(np.diff(head) / np.diff(stations))), 0.030001
            )
        xy = np.c_[stations, np.zeros_like(stations)]
        floor = indexed_surface_elevations(world["rail ballast"])(xy)
        roof = indexed_surface_elevations(world["bridge deck"])(xy)
        np.testing.assert_allclose(roof - floor, RAIL_BORE_CLEARANCE_M, atol=1e-7)
        self.assertTrue(
            np.isfinite(indexed_surface_elevations(world["road"])([[25, 0]])).all()
        )

    def test_covered_bore_remains_traversable_beyond_the_scene_crop(self):
        scene = self._scene((64,), 8)
        scene.height = lambda xy: np.clip(27 - abs(xy[:, 0]), 0, 8)
        self._crop_rail_graph(scene)
        radius = 10
        world = assemble(scene, radius)
        [tunnel] = world.architecture.rail_tunnels
        x = np.r_[np.linspace(-17, -11, 25), np.linspace(11, 17, 25)]
        outside = np.c_[x, np.zeros_like(x)]
        roof = indexed_surface_elevations(world["bridge deck"])(outside)
        floor = indexed_surface_elevations(world["rail ballast"])(outside)
        np.testing.assert_allclose(roof - floor, tunnel.bore.clearance)
        rail = indexed_surface_elevations(world["rail head"])
        for y in (-0.75, 0.75):
            self.assertTrue(np.all(rail(np.c_[x, np.full_like(x, y)]) > floor))
        self.assertTrue(np.all(np.isneginf(rail([[-41, 0.75], [41, 0.75]]))))

    def test_context_bore_keeps_the_built_deck_contact_outside_the_crop(self):
        scene = self._scene((64,), 8, west_bridge=((9, 64), (-16, 67)))
        self._crop_rail_graph(scene)
        extent = shapely.box(-25, -25, 25, 25)
        vertices, quads = terrain_grid(scene, 25)
        contact = (-55, 0)
        deck_level = 0.48

        def elevation_at_port(point, gauge, _reach):
            np.testing.assert_allclose(point, contact, atol=1e-8, rtol=0)
            self.assertEqual(gauge, RailRecipe().gauge_m)
            return deck_level

        [tunnel], _ = plan_rail_tunnels(
            scene.transport_graph,
            scene.metric,
            (),
            (),
            extent,
            (),
            (),
            vertices,
            quads,
            scene.height,
            features=scene.features,
            frozen=(),
            context_graph=scene.rail_context_graph,
            outside_height=scene.height,
            outside_deck=elevation_at_port,
        )
        centre = tunnel.bore.points[:, [0, -1]].mean(axis=1)
        if centre[0, 0] > centre[-1, 0]:
            centre = centre[::-1]
        np.testing.assert_allclose(
            centre[0], [*contact, deck_level + BALLAST_DEPTH], atol=1e-6
        )
        self.assertAlmostEqual(centre[1, 2], centre[0, 2], places=6)

    def test_context_bore_clears_a_portal_conflict_with_its_anchors_fixed(self):
        scene = self._scene((64,), 8)
        self._crop_rail_graph(scene)
        extent = shapely.box(-25, -25, 25, 25)
        obstacle = shapely.box(-33.2, -2.05, -32.8, -1.9)
        vertices, quads = terrain_grid(scene, 25)
        bores, _ = plan_rail_tunnels(
            scene.transport_graph,
            scene.metric,
            (),
            (),
            extent,
            (
                shapely.MultiPolygon(
                    [
                        shapely.box(-3.25, -25, 3.25, 25),
                        *(
                            shapely.box(-100, 90 + 5 * i, 100, 94 + 5 * i)
                            for i in range(40)
                        ),
                    ]
                ),
            ),
            (obstacle,),
            vertices,
            quads,
            scene.height,
            features=scene.features,
            frozen=(),
            context_graph=scene.rail_context_graph,
            outside_height=scene.height,
        )
        [tunnel] = bores
        points = tunnel.bore.points
        outline = shapely.Polygon(np.r_[points[:, 0, :2], points[::-1, -1, :2]])
        self.assertFalse(outline.intersects(obstacle))
        np.testing.assert_allclose(
            points[[0, -1]].mean(axis=1)[:, :2], [[-55, 0], [55, 0]], atol=1e-8
        )
        self.assertEqual(tunnel.bore.clearance, RAIL_BORE_CLEARANCE_M)

    def _station_portal(self):
        scene = self._scene((64,), 8)
        project = scene.metric
        scene.metric = lambda lon, lat: project(lon, lat) + [20, 0]
        scene.surface_rail_courses = tuple(
            surface_rail_courses(scene.transport_graph, scene.metric)
        )
        scene.surface_rail_lines = tuple(line for _, line in scene.surface_rail_courses)
        scene.rail_context_graph = scene.transport_graph
        scene.height = lambda xy: np.clip(25 - abs(xy[:, 0] - 20), 0, 8)
        scene.features = [
            (layer, shapely.transform(shape, lambda xy: xy + [20, 0]), tags)
            for layer, shape, tags in scene.features
        ]
        enclosure = shapely.box(-14, -5, 4, 5)
        shell = ("building", enclosure, {"render_height": 7})
        scene.features.append(shell)
        return scene

    def test_hall_walkway_keeps_the_station_approach_and_boarding_edge(self):
        scene = self._station_portal()
        walkway = shapely.LineString([(-9, -18), (-9, 18)])
        scene.features.extend(
            [
                (
                    "transportation",
                    shapely.box(-30, 2, -14, 5),
                    {"class": "path", "subclass": "platform"},
                ),
                ("transportation", walkway, {"class": "path", "subclass": "footway"}),
            ]
        )
        world = assemble(scene, 38)
        [tunnel] = world.architecture.rail_tunnels
        self.assertTrue(tunnel.replaced_formations)
        [platform] = world.architecture.surface_platforms
        self.assertTrue(platform.boarding_edges)
        self.assertLess(
            platform.footprint.intersection(tunnel.bore.openings).area, 1e-5
        )
        scene.features[-1] = ("transportation", walkway, {"class": "secondary"})
        self.assertFalse(assemble(scene, 38).architecture.rail_tunnels)

    def _platform_at_tunnel_mouth(self):
        scene = self._station_portal()
        tags = {
            "id": 101,
            "class": "path",
            "subclass": "platform",
            "brunnel": "tunnel",
            "layer": -1,
        }
        scene.features.append(("transportation", shapely.box(-23, 2, 26, 12), tags))
        return scene

    def test_platform_ramp_does_not_cross_a_road(self):
        scene = self._platform_at_tunnel_mouth()
        road = shapely.LineString([(-32, 20), (10, 20)])
        scene.features.append(
            ("transportation", road, {"class": "secondary", "id": 202})
        )
        world = assemble(scene, 38)
        [platform] = world.architecture.surface_platforms
        self.assertFalse(platform.landings)
        x = np.arange(-30, 8, 0.25)
        heights = indexed_surface_elevations(world["road"])(
            np.c_[x, np.full_like(x, 20)]
        )
        self.assertTrue(np.isfinite(heights).all())

    def test_exposed_platform_connects_ground_to_rail_at_tunnel_mouth(self):
        scene = self._platform_at_tunnel_mouth()
        world = assemble(scene, 38)
        [platform] = world.architecture.surface_platforms
        [tunnel] = world.architecture.rail_tunnels
        self.assertEqual((platform.source_way, platform.source_layer), (101, -1))
        self.assertLessEqual(
            platform.footprint.bounds[2], tunnel.covered_footprint.bounds[0] + 1e-6
        )
        [landing] = platform.landings
        inside, start = np.array(landing.approach.coords)
        along = (start - inside) / np.linalg.norm(start - inside)
        paving = indexed_surface_elevations(world["paving"])
        ground = indexed_surface_elevations(world["ground"])
        for offset in (-0.7, 0, 0.7):
            xy = (
                start
                + offset * along[::-1] * [-1, 1]
                + np.arange(-1, 25, 0.05)[:, None] * along
            )
            z = paving(xy)
            self.assertTrue(np.isfinite(z[0]))
            self.assertFalse(np.isfinite(z[-1]))
            z = np.where(np.isfinite(z), z, ground(xy))
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(abs(np.diff(z)).max(), 0.05 * MAXIMUM_GRADE + 1e-6)
        heads = indexed_surface_elevations(world["rail head"])
        x = np.arange(-22, -15, 0.1)
        rail = heads(np.c_[x, np.full_like(x, RAIL_HEAD_SPACING_M / 2)])
        step = paving(np.c_[x, np.full_like(x, BALLAST_WIDTH / 2 + 0.05)]) - rail
        np.testing.assert_allclose(step, 0.8, atol=0.01)

    def test_context_portal_uses_a_through_enclosure_with_enough_roof_height(self):
        scene = self._station_portal()
        shell = scene.features[-1]
        enclosure = shell[1]
        world = assemble(scene, 38)
        [tunnel] = world.architecture.rail_tunnels
        self.assertEqual(tunnel.enclosures, (enclosure,))
        self.assertEqual(tunnel.portal_enclosures, (enclosure,))
        self.assertIn("tunnel concrete", world)
        self.assertNotIn("foundation", world)
        self.assertNotIn("glass", world)
        lining = indexed_surface_elevations(world["bridge deck"])
        ballast = indexed_surface_elevations(world["rail ballast"])
        inside = np.c_[np.linspace(-8, 8, 65), np.zeros(65)]
        np.testing.assert_allclose(
            lining(inside) - ballast(inside), RAIL_BORE_CLEARANCE_M, atol=1e-8
        )
        self.assertTrue(np.isneginf(lining([[-17, 0]])[0]))
        for offset in (-1, 1):
            x = np.linspace(-19, 8, 109)
            rail = indexed_surface_elevations(world["rail head"])
            self.assertTrue(
                np.isfinite(rail(np.c_[x, np.full_like(x, offset * 0.7535)])).all()
            )
        scene.features[-1] = ("building", enclosure, shell[2] | {"colour": "#888273"})
        tinted = assemble(scene, 38)
        self.assertIn("tunnel concrete #888273", tinted)
        self.assertNotIn("tunnel concrete", tinted)
        scene.features[-1] = (
            "building",
            shapely.box(-14, -5, -4, 5),
            {"render_height": 7},
        )
        world = assemble(scene, 38)
        self.assertEqual(len(world.architecture.rail_tunnels), 1)
        lining = indexed_surface_elevations(world["bridge deck"])
        self.assertTrue(np.isneginf(lining([[-8, 0]])[0]))
        scene.features[-1] = ("building", enclosure, {"render_height": 3})
        self.assertFalse(assemble(scene, 38).architecture.rail_tunnels)

    def test_context_bore_keeps_rails_and_sleepers_on_a_trimmed_open_approach(self):
        scene = self._scene((64,), 8)
        self._crop_rail_graph(scene)
        extent = shapely.box(-25, -25, 25, 25)
        vertices, quads = terrain_grid(scene, 25)

        def fit(barrier):
            bores, _ = plan_rail_tunnels(
                scene.transport_graph,
                scene.metric,
                (),
                (),
                extent,
                (shapely.box(-3.25, -25, 3.25, 25),),
                (barrier,),
                vertices,
                quads,
                scene.height,
                features=scene.features,
                frozen=(),
                context_graph=scene.rail_context_graph,
                outside_height=scene.height,
            )
            return bores

        beside = shapely.box(40, -4.7, 48, -1.40)
        [tunnel] = fit(beside)
        points = tunnel.bore.points
        outline = shapely.Polygon(np.r_[points[:, 0, :2], points[::-1, -1, :2]])
        self.assertFalse(outline.intersects(beside))
        np.testing.assert_allclose(points[:, :, 1].mean(axis=1), 0, atol=1e-8)
        widths = np.linalg.norm(points[:, 0, :2] - points[:, -1, :2], axis=1)
        np.testing.assert_allclose(widths[[0, -1]], BALLAST_WIDTH)
        first, last = tunnel.bore.covered
        np.testing.assert_allclose(widths[first : last + 1], RAIL_BORE_WIDTH_M)
        self.assertAlmostEqual(widths.min(), 2.80, places=4)
        self.assertEqual(tunnel.bore.clearance, RAIL_BORE_CLEARANCE_M)
        for _, xyz, faces in tunnel.hardware:
            self.assertTrue(
                shapely.covers(outline.buffer(4e-6), shapely.points(xyz[:, :2])).all()
            )
        self.assertFalse(fit(shapely.box(40, -4.7, 48, -1.25)))

    def test_cover_fit_preserves_rail_ties_when_the_hill_is_too_low(self):
        meshes = assemble(self._scene((60,), 3), 61)
        [tunnel] = meshes.architecture.rail_tunnels
        self.assertGreater(np.max(abs(tunnel.bore.lift.displacement)), 1.0)
        z = tunnel.bore.points
        np.testing.assert_allclose(z[[0, -1], :, 2], 0.18, atol=1e-6)
        roof = support_height(meshes["bridge deck"], (0, 4)).min()
        floor = support_height(meshes["rail ballast"], (0, 4)).min()
        self.assertAlmostEqual(roof - floor, RAIL_BORE_CLEARANCE_M)
        road = support_height(meshes["road"], (0, 4)).min()
        self.assertGreater(road, roof)
        self.assertGreater(road, 3.0)

    def test_curved_approach_keeps_full_sleeper_support_where_exactly_clear(self):
        scene = self._scene((64,), 8)
        vertices, quads = terrain_grid(scene, 61)
        faces = terrain_triangles(quads)
        ground = GroundSections(vertices, quads, scene.height, ())
        terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
        neighbour = shapely.box(42, -4.5, 45.9, -1.301)
        rail = RailRecipe()
        section = prepare_tunnel(
            shapely.LineString(((-55, 0), (46, 0), (49, 0.6), (55, 1.8))),
            RAIL_BORE_WIDTH_M,
            (22, 88),
            shapely.box(-61, -61, 61, 61),
            shapely.box(-3, -2, 3, 2),
            neighbour,
            terrain,
            ground,
            scene.height,
            (vertices, faces),
            rail_floor=True,
            approach_width=BALLAST_WIDTH,
            approach_width_limits=(rail.gauge_m, rail.sleeper_length_m),
        )
        self.assertTrue(neighbour.disjoint(section.footprint))
        floor, clearance, _ = fit_floor(
            section,
            (0.0, 0.0),
            (vertices, faces),
            None,
            (RAIL_BORE_CLEARANCE_M,) * 2,
            grade=MAXIMUM_RAIL_GRADE,
            grade_change=0.002,
        )
        self.assertIsNotNone(_track_hardware(tunnel_surface(section, floor, clearance)))

    def test_rail_passage_cuts_the_occupied_height_out_of_a_building_foundation(self):
        scene = self._scene((64,), 8, road_x=74)
        terrain = scene.height
        scene.height = lambda xy: terrain(xy) - 0.6 * np.maximum(-xy[:, 1] - 4, 0)
        scene.features.append(
            ("building", shapely.box(-2, -9, 2, 7), {"render_height": 12})
        )
        world = assemble(scene, 61)
        [tunnel] = world.architecture.rail_tunnels
        points, faces = world["foundation"]
        panels = np.asarray(points)[faces]
        selected = np.isclose(panels[:, :, 0], -2).all(axis=1)
        wall = shapely.union_all(shapely.polygons(panels[selected, :, 1:]))
        floor = indexed_surface_elevations(world["rail ballast"])([[-2, 0]])[0]
        self.assertTrue(np.isfinite(floor))
        self.assertFalse(shapely.intersects_xy(wall, 0, floor + 1.7))
        self.assertTrue(shapely.contains_xy(wall, 3, floor + 1.7))
        self.assertTrue(
            shapely.contains_xy(wall, 0, floor + tunnel.bore.clearance + 0.05)
        )

    def test_parallel_bores_share_one_terrain_fit_beneath_the_same_road(self):
        meshes = assemble(self._scene((60, 68), 3), 61)
        first, second = meshes.architecture.rail_tunnels
        self.assertFalse(first.bore.footprint.intersects(second.bore.footprint))
        self.assertEqual(
            sum(t.bore.lift is not None for t in meshes.architecture.rail_tunnels), 1
        )
        ballast = indexed_surface_elevations(meshes["rail ballast"])
        road = indexed_surface_elevations(meshes["road"])
        roof = indexed_surface_elevations(meshes["bridge deck"])
        x = np.linspace(-54, 54, 217)
        for y in (-4, 4):
            xy = np.column_stack((x, np.full_like(x, y)))
            floor = ballast(xy)
            self.assertTrue(np.isfinite(floor).all())
            np.testing.assert_allclose(floor[[0, -1]], 0.18, atol=1e-6)
            self.assertLessEqual(
                np.abs(np.diff(floor)).max() / 0.5, MAXIMUM_RAIL_GRADE + 1e-6
            )
            centre = xy[len(x) // 2 : len(x) // 2 + 1]
            np.testing.assert_allclose(
                roof(centre) - ballast(centre), RAIL_BORE_CLEARANCE_M, atol=1e-6
            )
            self.assertGreaterEqual(
                float((road(centre) - roof(centre))[0]), 0.30 - 1e-6
            )

    def test_open_approach_passes_a_parallel_track_without_reducing_bore_width(self):
        scene = self._scene((64,), 8, beside=[(106, 68), (123, 68)], lateral_scale=0.85)
        world = assemble(scene, 61)
        [tunnel] = world.architecture.rail_tunnels
        points = tunnel.bore.points
        widths = np.linalg.norm(points[:, 0, :2] - points[:, -1, :2], axis=1)
        first, last = tunnel.bore.covered
        np.testing.assert_allclose(widths[[0, -1]], BALLAST_WIDTH)
        np.testing.assert_allclose(widths[first : last + 1], RAIL_BORE_WIDTH_M)
        first_track = indexed_surface_elevations(world["rail ballast"])
        stations = np.linspace(42.5, 54.5, 25)
        for y in (0, -3.4):
            self.assertTrue(
                np.isfinite(
                    first_track(np.c_[stations, np.full_like(stations, y)])
                ).all()
            )
        beside = shapely.box(42, -3.4 - BALLAST_WIDTH / 2, 59, -3.4 + BALLAST_WIDTH / 2)
        self.assertFalse(tunnel.bore.openings.intersects(beside))

    def test_bore_joins_the_measured_end_of_a_retained_shared_formation(self):
        scene = self._scene((64,), 8)
        terrain = scene.height
        scene.height = lambda xy: terrain(xy) + 0.01 * np.maximum(0, xy[:, 0] - 42)
        extent = shapely.box(-61, -61, 61, 61)
        approach = shapely.LineString(((-55, 0), (-33, 0)))
        [west] = plan_surface_rail(
            (), extent, scene.height, blocked=(), routes=(approach,)
        )
        axes = (
            shapely.LineString(((42, 0), (55, 0))),
            shapely.LineString(((42, 3), (59, 3))),
        )
        outline = shapely.union_all(
            shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat"), grid_size=1e-6
        )
        bed, hardware = fit_rail_bed(
            outline, TrackLayout(axes, ()), axes, scene.height, (), ()
        ).product()
        np.testing.assert_allclose(bed.centreline[0], (42, 3))
        with patch(
            "outshine.world.ground_contacts.plan_surface_rail",
            return_value=[west, (bed, hardware)],
        ):
            world = assemble(scene, 61)
        [tunnel] = world.architecture.rail_tunnels
        self.assertEqual(tunnel.replaced_formations, {0})
        self.assertEqual(tunnel.bore.footprint.intersection(bed.footprint).area, 0)
        entry = tunnel.bore.points[-1]
        np.testing.assert_allclose(entry[:, 0], 42, atol=1e-6)
        np.testing.assert_allclose(entry[:, 2], bed.heights(entry), atol=1e-6)
        grade = (entry[0, 2] - tunnel.bore.points[-2, 0, 2]) / (
            entry[0, 0] - tunnel.bore.points[-2, 0, 0]
        )
        self.assertAlmostEqual(grade, 0.01, places=5)
        vertices, faces = world["bridge deck"]
        triangles = np.asarray(vertices)[faces]
        caps = triangles[np.all(abs(triangles[:, :, 0] - 42) < 2e-6, axis=1)]
        cap_centres = caps[:, :, 1].mean(axis=1)
        self.assertFalse(np.any(abs(cap_centres) < 1.4))
        self.assertTrue(np.any(abs(cap_centres - 3) < 1.4))

    def test_bore_joins_the_built_deck_without_a_separate_ground_ramp(self):
        for recipe in (RailRecipe(), RailRecipe(gauge_m=1.067)):
            with self.subTest(gauge=recipe.gauge_m):
                scene = self._scene((64,), 8, west_bridge=((9, 64), (-16, 67)))
                if recipe.gauge_m != RailRecipe().gauge_m:
                    design = rail_designs_by_way(
                        [
                            {
                                "ways": [1, 2, 3, 9],
                                "gauge_mm": round(recipe.gauge_m * 1000),
                                "maximum_bore_grade": 1 / 33,
                                "references": ["Track design record"],
                            }
                        ]
                    )
                    scene.rail_design_for = index_rail_designs(
                        design, scene.transport_graph, scene.metric
                    )
                track = shapely.LineString(((-55, 0), (-80, -3)))
                direction = np.array([-25.0, -3]) / track.length
                deck = ElevatedRailDeck(
                    track.buffer(2.2, cap_style="flat"),
                    (track,),
                    (),
                    (),
                    direction,
                    0.0,
                    "rail",
                    (),
                    track_recipes=(recipe,),
                )
                with patch(
                    "outshine.world.ground_contacts.plan_elevated_rail",
                    return_value=[deck],
                ):
                    world = assemble(scene, 92)
                [tunnel] = world.architecture.rail_tunnels
                floor = indexed_surface_elevations(world["rail ballast"])
                rail = indexed_surface_elevations(world["rail head"])
                points = [-55, 0] + np.linspace(-0.12, 0.12, 17)[:, None] * direction
                np.testing.assert_allclose(floor(points), BALLAST_DEPTH, atol=1e-6)
                offset = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
                normal = direction[::-1] * [-1, 1]
                joint = points[len(points) // 2]
                either_side = joint + np.array([-0.001, 0.001])[:, None] * direction
                samples = np.vstack((points[[0, -1]], either_side))
                for side in (-offset, offset):
                    heights = rail(samples + side * normal)
                    self.assertTrue(np.isfinite(heights).all())
                    np.testing.assert_allclose(heights, heights[0], atol=1e-6)
                edge = tunnel.bore.points[[0, -1]][:, [0, -1]].mean(axis=1)
                np.testing.assert_allclose(
                    edge[np.argmin(edge[:, 0])], [-55, 0, BALLAST_DEPTH], atol=1e-6
                )
                if recipe.gauge_m != RailRecipe().gauge_m:
                    incompatible = replace(deck, track_recipes=(RailRecipe(),))
                    with patch(
                        "outshine.world.ground_contacts.plan_elevated_rail",
                        return_value=[incompatible],
                    ):
                        self.assertFalse(assemble(scene, 92).architecture.rail_tunnels)

    def test_rail_portal_accepts_a_shared_end_but_rejects_overlap(self):
        def height(xy):
            return np.zeros(len(xy))

        vertices, quads = terrain_grid(SimpleNamespace(height=height), 100)
        faces = terrain_triangles(quads)
        ground = GroundSections(vertices, quads, height, ())
        tree = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
        for overlap in (0, 0.1):
            with self.subTest(overlap=overlap):
                section = prepare_tunnel(
                    shapely.LineString(((-90, 0), (48, 0))),
                    RAIL_BORE_WIDTH_M,
                    (70, 134),
                    shapely.box(-100, -100, 100, 100),
                    shapely.box(-96, -2, -90 + overlap, 2),
                    shapely.Polygon(),
                    tree,
                    ground,
                    height,
                    (vertices, faces),
                    rail_floor=True,
                    approach_width=BALLAST_WIDTH,
                )
                self.assertEqual(section is None, overlap > 0)

    def test_coupled_ballast_and_bore_fit_preserves_the_verified_far_end(self):
        def height(xy):
            hill = np.maximum(0, 4.2 - 0.3 * np.maximum(0, abs(xy[:, 0] - 16) - 9))
            return hill + (xy[:, 0] > 45) * 0.012 * abs(xy[:, 1])

        vertices, quads = terrain_grid(SimpleNamespace(height=height), 100)
        faces = terrain_triangles(quads)
        ground = GroundSections(vertices, quads, height, ())
        tree = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
        wet = shapely.Polygon()
        section = prepare_tunnel(
            shapely.LineString(((-90, 0), (48, 0))),
            RAIL_BORE_WIDTH_M,
            (70, 134),
            shapely.box(-100, -100, 100, 100),
            shapely.box(12, -2, 20, 2),
            wet,
            tree,
            ground,
            height,
            (vertices, faces),
            rail_floor=True,
            approach_width=BALLAST_WIDTH,
        )
        self.assertIsNotNone(section)
        prior = section.pavement.prior.copy()
        prior[[0, -1]] = 0.18
        section = replace(section, pavement=replace(section.pavement, prior=prior))
        self.assertIsNone(
            fit_floor(
                section,
                (0.0, 0.0),
                (vertices, faces),
                None,
                (4.7, 4.7),
                grade=0.03,
                grade_change=0.002,
            )
        )
        axis = shapely.LineString(((48.000002, 0), (96, 0)))
        outline = axis.buffer(BALLAST_WIDTH / 2, cap_style="flat")
        half = BALLAST_WIDTH / 2
        cap = shapely.LineString(((96, -half), (96, half)))
        existing = np.array([[x, y] for y in (-half, 0.31, half) for x in (96, 103)])
        y = existing[:, 1]
        elevation = 0.22 + 0.004 * (existing[:, 0] - 96) + 0.012 * y
        elevation += 0.008 * np.maximum(0, y - 0.31)
        retained = SurfaceSampler(
            Mesh(
                np.c_[existing, elevation],
                np.array([[0, 1, 3], [0, 3, 2], [2, 3, 5], [2, 5, 4]]),
            ),
            xy_tolerance_m=3e-6,
            height_tolerance_m=4e-6,
        )
        anchor = RailBallastAnchor(shapely.reverse(axis), cap, retained)
        bed, (bore,) = fit_connected_rail_ballast(
            outline,
            (axis,),
            height,
            (),
            (RailBoreConnection(section, axis, -1, 0.0, 4.7),),
            anchors=(anchor,),
        )
        self.assertAlmostEqual(bore.points[0, 0, 2], 0.18)
        self.assertLess(bore.points[-1, 0, 2], 0)
        floor = SurfaceSampler(
            bed, xy_tolerance_m=3e-6, height_tolerance_m=4e-6
        ).partition_heights
        edge = bore.points[-1]
        np.testing.assert_allclose(edge[:, 2], floor(edge[:, :2]), atol=1e-7)
        across = np.c_[np.full(33, 48), np.linspace(-1.65, 1.65, 33)]
        np.testing.assert_allclose(floor(across), edge[0, 2], atol=1e-7)
        run = section.station[-1] - section.station[-2]
        bore_grade = (edge[0, 2] - bore.points[-2, 0, 2]) / run
        bed_grade = (floor(np.array([[48.1, 0]]))[0] - edge[0, 2]) / 0.1
        self.assertAlmostEqual(bore_grade, bed_grade, places=5)
        terminal = np.c_[np.full(33, 96), np.linspace(-half, half, 33)]
        np.testing.assert_allclose(
            floor(terminal), retained.partition_heights(terminal), atol=2e-7, rtol=0
        )
        self.assertTrue(np.any(np.all(bed.vertices[:, :2] == [96, 0.31], axis=1)))
        joint = np.array([[95.95, 0], [96, 0]])
        self.assertAlmostEqual(np.diff(floor(joint))[0] / 0.05, 0.004, places=6)

    def test_scene_refits_shared_ballast_and_retains_the_adjacent_track(self):
        rail = {"class": "rail", "subclass": "rail"}
        ways = [
            way(1, [(19, 64), (54, 64)], rail),
            way(2, [(54, 64), (86, 64)], rail | {"brunnel": "tunnel", "layer": -1}),
            way(3, [(86, 64), (112, 64)], rail),
            way(4, [(72, 44), (72, 84)], {"class": "secondary"}),
            way(5, [(91, 60), (112, 60)], rail),
        ]
        graph = route_graph({WEST: layer(*ways, extent=128)})

        def project(lon, lat):
            return metric(lon, lat) * [2, 1]

        def height(xy):
            hill = np.maximum(0, 4.2 - 0.3 * np.maximum(0, abs(xy[:, 0] - 16) - 9))
            return hill + (xy[:, 0] > 45) * 0.012 * abs(xy[:, 1])

        courses = tuple(surface_rail_courses(graph, project))
        scene = SimpleNamespace(
            height=height,
            metric=project,
            transport_graph=graph,
            surface_rail_courses=courses,
            surface_rail_lines=tuple(line for _, line in courses),
            features=[
                (
                    "transportation",
                    shapely.LineString(
                        (np.asarray(w["geometry"]["coordinates"]) - 64) * [2, -1]
                    ),
                    w["properties"],
                )
                for w in ways
            ],
        )
        extent = shapely.box(-110, -110, 110, 110)
        [west] = plan_surface_rail(
            (),
            extent,
            height,
            blocked=(),
            routes=(shapely.LineString(((-90, 0), (-20, 0))),),
        )
        axes = (
            shapely.LineString(((48, 0), (96, 0))),
            shapely.LineString(((54, 4), (96, 4))),
        )
        outline = shapely.union_all(
            shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat")
        )
        old, hardware = fit_rail_bed(
            outline, TrackLayout(axes, ()), axes, height, (), ()
        ).product()
        with patch(
            "outshine.world.ground_contacts.plan_surface_rail",
            return_value=[west, (old, hardware)],
        ):
            world = assemble(scene, 110)
        [tunnel] = world.architecture.rail_tunnels
        self.assertIsNone(tunnel.bore.lift)
        roof = indexed_surface_elevations(world["bridge deck"])
        floor = indexed_surface_elevations(world["rail ballast"])
        road = indexed_surface_elevations(world["road"])
        crossing = np.array([[16.0, 0]])
        self.assertAlmostEqual(
            float((roof(crossing) - floor(crossing))[0]), RAIL_BORE_CLEARANCE_M
        )
        self.assertAlmostEqual(float(road(crossing)[0]), 4.2)

        (seam,) = floor(np.array([[48.0, 0]]))
        self.assertLess(seam, -0.01)
        across = np.c_[
            np.full(17, 48), np.linspace(-BALLAST_WIDTH / 2, BALLAST_WIDTH / 2, 17)
        ]
        np.testing.assert_allclose(floor(across), seam, atol=1e-6)
        terminals = np.vstack(
            [
                np.c_[
                    np.full(17, 96),
                    y + np.linspace(-BALLAST_WIDTH / 2, BALLAST_WIDTH / 2, 17),
                ]
                for y in (0, 4)
            ]
        )
        np.testing.assert_allclose(
            floor(terminals), old.surface.partition_heights(terminals), atol=1e-6
        )
        rail_heads = indexed_surface_elevations(world["rail head"])
        x = np.linspace(55, 95, 81)
        offset = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
        for side in (-offset, offset):
            self.assertTrue(
                np.isfinite(rail_heads(np.c_[x, np.full_like(x, 4 + side)])).all()
            )
