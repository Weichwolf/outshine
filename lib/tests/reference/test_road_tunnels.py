import unittest
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport import road_tunnels
from outshine.architecture.transport.buried_road import crop_road_bore, level_road_bore
from outshine.architecture.transport.crossing_profiles import ProfileJoin
from outshine.architecture.transport.deck_road_forks import plan_deck_road_forks
from outshine.architecture.transport.deck_road_tunnels import plan_deck_road_tunnels
from outshine.architecture.transport.passage_pavement import GroundSections
from outshine.architecture.transport.road_bore_approaches import (
    fit_open_road_approach,
    fit_road_bore_approach,
)
from outshine.architecture.transport.road_bridge_networks import RoadBridgeNetwork
from outshine.architecture.transport.road_connection import (
    cubic_road_connection,
    spline_road_connection,
)
from outshine.architecture.transport.road_deck_connection import (
    FittedRoadConnection,
    RoadDeckContact,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.road_tunnel_deck import (
    elevated_tunnel_panels,
    split_tunnel_deck,
)
from outshine.architecture.transport.road_tunnels import (
    PREFERRED_CLEARANCE,
    TerrainTunnel,
    fit_tunnel,
    plan_road_tunnels,
    tunnel_routes,
)
from outshine.architecture.transport.route_graph import RouteNode
from outshine.architecture.transport.shared_rail import shared_tunnel_rails
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import Viaduct
from outshine.contracts import Mesh
from outshine.geometry.route_sections import profile_triangles
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.lattice import terrain_grid, terrain_height
from outshine.world.mesh import assemble
from outshine.world.road_approach_assembly import RoadApproachAssembly
from outshine.world.view import support_height


class RoadTunnelTest(unittest.TestCase):
    def test_world_mounts_tunnel_and_open_span_ends_together(self):
        empty = shapely.Polygon()
        across = [-2, 0, 2]

        def points(stations, profile):
            x, y = np.meshgrid(stations, across, indexing="ij")
            z = np.broadcast_to(np.asarray(profile)[:, None], x.shape)
            return np.stack((x, y, z), axis=-1)

        tunnel = TerrainTunnel(
            shapely.box(-30, -2, 20, 2),
            shapely.box(-20, -2, 20, 2),
            points([-30, -20, -10, 0, 10, 20], [-6, -6, -3, 3, 3, 3]),
            profile_triangles(6),
            (0, 1),
            4.5,
            buried_start=True,
        )
        bore, deck = split_tunnel_deck(tunnel, 2, at_end=True)

        def span(top, lo, hi):
            return FittedRoadConnection(
                RoadBridgeNetwork(
                    shapely.box(lo, -2, hi, 2),
                    empty,
                    empty,
                    1,
                    frozenset(),
                    None,
                    top,
                    close_surface(top, 1),
                    (),
                    (),
                    piers=(),
                ),
                (),
            )

        def approach(receiver):
            return RoadApproachAssembly(
                bore,
                (span(deck, 0, 20), span(receiver, 20, 36)),
                tuple(
                    ProfileJoin(i, i + 1, shapely.LineString([(x, -2), (x, 2)]))
                    for i, x in enumerate((0, 20))
                ),
            )

        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        receiver = Mesh(points([20, 36], [3, 3]).reshape(-1, 3), profile_triangles(2))
        world = assemble(source, 29, road_approach=approach(receiver))
        self.assertEqual(len(world.road_bridge_surfaces), 2)
        self.assertTrue(world.support.transport_openings.covers(shapely.Point(-10, 0)))
        pavements = indexed_surface_elevations(world["road"])
        np.testing.assert_allclose(pavements([[0, 0], [20, 0], [28, 0]]), 3)
        bridge = indexed_surface_elevations(world["bridge deck"])
        np.testing.assert_array_less(bridge([[0, 0], [20, 0]]), [3.001, 3.001])
        ground = indexed_surface_elevations(world["ground"])
        np.testing.assert_allclose(ground([[2, 0], [19, 0], [21, 0]]), 0)
        self.assertEqual(ground([[-10, 0]])[0], -np.inf)

        shifted = Mesh(receiver.vertices + [0, 0, 0.1], receiver.triangles)
        rejected = assemble(source, 29, road_approach=approach(shifted))
        self.assertFalse(rejected.road_bridge_surfaces)
        self.assertTrue(rejected.support.transport_openings is None)

        plan = approach(receiver)
        ramp, receiving = plan.spans
        missing_deck = RoadDeckContact(
            71, 1, receiving.road.footprint, plan.joins[-1].contact
        )
        incomplete = replace(
            plan, spans=(ramp, replace(receiving, contacts=(missing_deck,)))
        )
        rejected = assemble(source, 29, road_approach=incomplete)
        self.assertFalse(rejected.road_bridge_surfaces)
        self.assertTrue(rejected.support.transport_openings is None)

    def test_tunnel_deck_starts_after_a_terrain_crest_inside_a_pavement_panel(self):
        station = np.arange(0, 26, 5)
        across = np.array([-2, 0, 2])
        floor = np.broadcast_to(np.array([-5, -5, -1, 3, 3, 3])[:, None], (6, 3))
        x, y = np.meshgrid(station, across, indexing="ij")
        points = np.stack((x, y, floor), axis=-1)
        bore = TerrainTunnel(
            shapely.box(0, -2, 25, 2),
            shapely.box(5, -2, 25, 2),
            points,
            profile_triangles(6),
            (0, 1),
            4.5,
            buried_start=True,
        )
        x, y = np.meshgrid([0, 16, 17, 18, 25], across, indexing="ij")
        crest = np.where((x == 17) & (y == 0), 2.4, 0.0)
        ground = Mesh(np.c_[x.ravel(), y.ravel(), crest.ravel()], profile_triangles(5))
        self.assertEqual(elevated_tunnel_panels(bore, ground, 1.0, at_end=True), 1)
        retained, deck = split_tunnel_deck(bore, 1, at_end=True)
        cut = shapely.box(5, -2, 20, 2)
        self.assertTrue(retained.openings.equals(cut))
        self.assertEqual(retained.cover, ((0, 1),))
        np.testing.assert_array_equal(retained.points[-1], deck.vertices[:3])
        self.assertEqual(len(retained.faces) + len(deck.triangles), len(bore.faces))

        mirrored = replace(
            bore,
            points=points[::-1],
            covered=(4, 5),
            buried_start=False,
            buried_end=True,
        )
        self.assertEqual(elevated_tunnel_panels(mirrored, ground, 1.0), 1)
        retained, deck = split_tunnel_deck(mirrored, 1)
        self.assertEqual(retained.cover, ((3, 4),))
        self.assertTrue(retained.openings.equals(cut))
        np.testing.assert_array_equal(retained.points[0], deck.vertices[-3:])

    def test_tunnel_selection_reuses_the_section_and_prefers_natural_cover(self):
        line = shapely.LineString([(0, 0), (10, 0)])
        alignment = SimpleNamespace(bore=line, approaches=(line, line))
        first, second = object(), object()
        fill = SimpleNamespace(clearance=road_tunnels.MINIMUM_CLEARANCE)
        natural = SimpleNamespace(clearance=PREFERRED_CLEARANCE)
        empty = shapely.Polygon()
        domain = shapely.box(-30, -30, 30, 30)
        for result in (None, natural):
            with (
                patch.object(
                    road_tunnels, "tunnel_routes", return_value=((line, (0, 1)),) * 2
                ),
                patch.object(
                    road_tunnels, "prepare_tunnel", side_effect=(first, second)
                ) as prepare,
                patch.object(
                    road_tunnels,
                    "_fit_tunnel_section",
                    side_effect=(None, fill, result),
                ) as fit,
            ):
                chosen = road_tunnels._fit_single_alignment(
                    alignment,
                    4,
                    (),
                    (),
                    domain,
                    empty,
                    empty,
                    None,
                    None,
                    None,
                    None,
                    empty,
                    empty,
                    platform_cover=False,
                )
            self.assertIs(chosen, fill if result is None else natural)
            self.assertEqual(prepare.call_count, 2)
            self.assertEqual(
                [call.args[0] for call in fit.call_args_list], [first, first, second]
            )

    def test_clamped_road_spline_rejects_a_tighter_curve_than_allowed(self):
        stations = [0, 25, 75, 100]
        points = [(0, 0), (0, 25), (8, 75), (8, 100)]
        tangents = [(0, 1), (0, 1)]
        axis = spline_road_connection(
            stations, points, tangents, minimum_radius_m=20, error_m=0.025
        )
        self.assertIsNotNone(axis)
        np.testing.assert_allclose(
            np.asarray(axis.coords)[[0, -1]], [points[0], points[-1]]
        )
        self.assertIsNone(
            spline_road_connection(
                stations, points, tangents, minimum_radius_m=2000, error_m=0.025
            )
        )

    def test_open_approach_through_a_mound_keeps_both_contact_grades(self):
        entry, exit = ((0, 0), (0, 1)), ((-24, 100), (-0.6, 1))
        axis = cubic_road_connection(
            entry, exit, handles=(0.25, 0.55), minimum_radius_m=20, error_m=0.025
        )
        self.assertIsNotNone(axis)
        self.assertIsNone(
            cubic_road_connection(
                entry, exit, handles=(0.25, 0.55), minimum_radius_m=2000, error_m=0.025
            )
        )

        def mound(xy):
            return 10 * np.sin(np.pi * np.clip(xy[:, 1] / 100, 0, 1)) ** 2

        ramp = fit_open_road_approach(axis, 3.75, 0.07, 0.15, mound, shapely.Polygon())
        self.assertIsNotNone(ramp)
        self.assertFalse(ramp.cover)
        self.assertEqual(ramp.openings, ramp.footprint)
        sampler = indexed_surface_elevations((ramp.points.reshape(-1, 3), ramp.faces))
        distances = np.linspace(0, axis.length, 201)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, distances))
        z = sampler(xy[1:-1])
        self.assertLess(np.max(abs(np.diff(z) / np.diff(distances[1:-1]))), 0.07002)
        self.assertLess(z[len(z) // 2], mound(xy)[len(xy) // 2])

    def test_world_emits_planned_excavation_and_clips_the_buried_continuation(self):
        def height(xy):
            return np.full(len(xy), 10.0)

        bore = fit_road_bore_approach(
            shapely.LineString([(0, -145), (0, 55)]),
            7.5,
            0.0,
            0.07,
            0.0,
            height,
            foundations=(),
            crossings=shapely.box(-4, -51, 4, -48),
            water=shapely.Polygon(),
        )
        source = SimpleNamespace(height=height, features=[])
        radius = 60
        world = assemble(source, radius, planned_road_tunnels=(bore,))
        opening = world.support.transport_openings
        section = shapely.point_on_surface(opening)
        xy = [section.coords[0]]
        self.assertTrue(bore.openings.covers(section))
        self.assertTrue(np.isfinite(indexed_surface_elevations(world["road"])(xy)[0]))
        self.assertEqual(indexed_surface_elevations(world["ground"])(xy)[0], -np.inf)
        roof, faces = (np.asarray(part) for part in world["bridge deck"])
        self.assertTrue(np.all(abs(roof[:, :2]) <= radius))
        self.assertFalse(np.any(np.all(roof[faces, 1] == -radius, axis=1)))

    def test_single_road_bore_approach_contacts_buried_and_ground_ports(self):
        axis = shapely.LineString([(0, 0), (0, 200)])
        deck = shapely.box(-4, 20, 4, 25)
        bore = fit_road_bore_approach(
            axis,
            7.5,
            0.0,
            0.07,
            0.0,
            lambda xy: np.full(len(xy), 10.0),
            foundations=(),
            crossings=deck,
            water=shapely.Polygon(),
        )
        self.assertIsNotNone(bore)
        self.assertTrue(bore.buried_start)
        self.assertFalse(bore.openings.intersects(deck))
        self.assertAlmostEqual(bore.points[0, :, 2].max(), 0.0)
        self.assertAlmostEqual(bore.points[-1, :, 2].min(), 10.0)
        self.assertTrue(bore.openings.covers(shapely.Point(0, 199)))

    def test_buried_road_crops_keep_floor_and_clearance_without_a_portal(self):
        axis = shapely.LineString([(-25, 1), (0, 0), (25, -1)])
        bore = level_road_bore(axis, 7.5)
        probes = [[-1.0, 0], [0, 0], [1.0, 0]]
        for extent in ((-10, -10, 4, 10), (-4, -10, 10, 10)):
            layers = tuple(crop_road_bore(bore, -10, 4.5, np.asarray, extent))
            self.assertEqual([p[0] for p in layers], ["road", "tunnel concrete"])
            for (_, vertices, faces), height in zip(layers, (-10, -5.5), strict=True):
                sample = indexed_surface_elevations((vertices, faces))
                np.testing.assert_allclose(sample(probes), height, rtol=0, atol=1e-8)
                east = vertices[faces, 0]
                self.assertFalse(np.any(np.all(east == extent[0], axis=1)))
                self.assertFalse(np.any(np.all(east == extent[2], axis=1)))
        long_straight = level_road_bore(shapely.LineString([(0, 0), (2000, 0)]), 7.5)
        self.assertEqual(len(long_straight.sections), 2)

    def test_reversible_lane_joins_two_directional_bores_on_one_surface(self):
        trunk = shapely.LineString([(-70, 0), (0, 0)])
        incoming = shapely.LineString([(125, -30), (0, 0)])
        outgoing = shapely.LineString([(0, 0), (125, 30)])
        roads = [
            shapely.LineString([(230, -55.2), (125, -30)]),
            shapely.LineString([(125, 30), (230, 55.2)]),
        ]
        minor = {"class": "minor", "oneway": 1}
        tunnel = minor | {"brunnel": "tunnel", "layer": -1}
        features = [
            (
                "transportation",
                trunk,
                minor | {"oneway": "reversible", "motor_vehicle": "private"},
            ),
            ("transportation", incoming, tunnel),
            ("transportation", outgoing, tunnel),
            *(("transportation", road, minor) for road in roads),
        ]
        extent = shapely.box(-240, -240, 240, 240)
        outline = shapely.box(-85, -6, 0, 6)
        lower = Viaduct(
            outline,
            trunk.buffer(1.6, cap_style="flat"),
            2,
            frozenset({id(trunk)}),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            85,
            8,
            0,
            stack_spacing=0.0,
            prescribed_profile=True,
        )
        upper = replace(lower, elevation=15, stack_spacing=7.0, outline_layer=3)

        def terrain(xy):
            return np.clip((xy[:, 0] + 15) * 0.15, -4, 9)

        vertices, quads = terrain_grid(SimpleNamespace(height=terrain), 240)
        args = (
            (lower, upper),
            extent,
            (),
            (),
            shapely.Polygon(),
            vertices,
            quads,
            terrain,
            (),
            (),
        )
        [fork] = plan_deck_road_forks(features, *args)
        self.assertEqual(len(fork.arms), 2)
        self.assertTrue(
            fork.arms[0].bore.footprint.disjoint(fork.arms[1].bore.footprint)
        )
        floor = indexed_surface_elevations((fork.floor.vertices, fork.floor.triangles))
        for arm in fork.arms:
            bore = arm.bore
            seam = bore.points[0, [0, -1], :2].mean(axis=0)
            mouth = indexed_surface_elevations((bore.points.reshape(-1, 3), bore.faces))
            self.assertAlmostEqual(floor(seam[None])[0], mouth(seam[None])[0], places=5)
            self.assertGreaterEqual(bore.clearance, 4.0)
            self.assertGreater(bore.covered[1], bore.covered[0])
        features[1] = ("transportation", incoming.reverse(), tunnel)
        self.assertEqual(plan_deck_road_forks(features, *args), ())

    def test_private_tunnel_descends_from_lower_deck_to_covered_bore(self):
        bridge = shapely.LineString([(-48, 0), (0, 0)])
        tunnel = shapely.LineString([(0, 0), (115, 0)])
        receiving = shapely.LineString([(115, 0), (210, 0)])
        road = {"class": "minor", "oneway": 1, "lanes": 1}
        features = (
            (
                "transportation",
                bridge,
                road | {"brunnel": "bridge", "layer": 2, "motor_vehicle": "private"},
            ),
            ("transportation", tunnel, road | {"brunnel": "tunnel", "layer": -1}),
            ("transportation", receiving, road),
        )
        footprint = shapely.box(-48, -5, 30, 5)
        empty = shapely.Polygon()
        lower = Viaduct(
            footprint,
            bridge.buffer(1.375, cap_style="flat"),
            2,
            frozenset({id(bridge)}),
            empty,
            np.zeros(2),
            np.array([1.0, 0.0]),
            78,
            1.0,
            0.0,
            stack_spacing=0.0,
            prescribed_profile=True,
        )
        upper = Viaduct(
            footprint,
            empty,
            3,
            frozenset(),
            empty,
            np.zeros(2),
            np.array([1.0, 0.0]),
            78,
            8.0,
            0.0,
            stack_spacing=7.0,
            prescribed_profile=True,
        )

        def height(xy):
            return 0.1 * np.clip(xy[:, 0], 0, 62)

        extent = shapely.box(-240, -240, 240, 240)
        vertices, _ = terrain_grid(SimpleNamespace(height=height), 240)
        protected = (receiving.buffer(1.375, cap_style="flat"),)
        [product] = plan_deck_road_tunnels(
            features, (lower, upper), extent, protected, (), vertices, height
        )
        bore = product.bore
        centres = bore.points.mean(axis=1)
        first, last = bore.covered
        self.assertAlmostEqual(centres[0, 2], 1.0)
        self.assertAlmostEqual(centres[-1, 2], 6.2)
        self.assertGreater(centres[first, 0], 30.0)
        self.assertGreater(centres[last, 0] - centres[first, 0], 6.0)
        self.assertGreaterEqual(bore.clearance, 4.0)
        self.assertTrue(footprint.covers(product.deck_cut))
        self.assertGreater(product.deck_cut.area, 50)
        across = shapely.box(15, -3, 17, 3)
        self.assertFalse(
            plan_deck_road_tunnels(
                features, (lower, upper), extent, protected, (across,), vertices, height
            )
        )

        tunnel = shapely.LineString([(0, 0), (230, 0)])
        receiving = shapely.LineString([(230, 0), (345, 0)])
        features = (
            features[0],
            ("transportation", tunnel, features[1][2]),
            ("transportation", receiving, road),
        )
        extent = shapely.box(-350, -350, 350, 350)
        lower = replace(lower, elevation=7.5)
        upper = replace(upper, elevation=15.5, stack_spacing=8.0)

        def sloping_ground(xy):
            return 0.07 * np.clip(xy[:, 0], 0, 120)

        vertices, _ = terrain_grid(SimpleNamespace(height=sloping_ground), 350)
        cross_street = shapely.box(5, -30, 9, 30)
        (approach,) = plan_deck_road_tunnels(
            features,
            (lower, upper),
            extent,
            (receiving.buffer(1.375, cap_style="flat"),),
            (),
            vertices,
            sloping_ground,
            roads=(cross_street,),
        )
        self.assertGreater(approach.elevated_sections, 0)
        self.assertTrue(approach.bore.openings.disjoint(cross_street))

    def test_tunnel_keeps_a_turnout_when_the_wider_rail_bed_conflicts(self):
        domain = ("land", 0, "", "", False)
        paths = (
            ((-48, 0), (0, 0)),
            ((0, 0), (48, 0)),
            ((0, 0), (48, 12)),
            ((26, -16), (26, 16)),
        )
        courses = [
            (
                tuple(RouteNode(point, domain) for point in path),
                shapely.LineString(path),
            )
            for path in paths
        ]
        outline = shapely.box(18, -20, 22, 20)
        tunnel = TerrainTunnel(
            outline,
            shapely.Polygon(),
            np.array([[(18, -20, -6), (22, -20, -6)], [(18, 20, -6), (22, 20, -6)]]),
            profile_triangles(2, 2),
            (0, 1),
            PREFERRED_CLEARANCE,
        )
        pieces = [line for _, line in courses]
        [(bed, hardware)] = shared_tunnel_rails(
            pieces,
            courses,
            shapely.box(-51, -20, 51, 19),
            shapely.Polygon(),
            (tunnel,),
            lambda xy: np.zeros(len(xy)),
        )
        self.assertTrue(bed.footprint.covers(shapely.Point(-35, 0)))
        self.assertTrue(bed.footprint.covers(shapely.Point(38, 9.5)))
        self.assertFalse(bed.footprint.covers(shapely.Point(26, -12)))
        xy = np.array([(20, 0), (20, 5)])
        np.testing.assert_allclose(bed.heights(xy), 0.18, atol=1e-7)
        self.assertTrue(all(len(triangles) for _, _, triangles in hardware))

    def test_tunnel_routes_stop_at_the_built_switch_and_exclude_remote_tracks(self):
        domain = ("land", 0, "", "", False)
        paths = (
            ((-48, 0), (0, 0)),
            ((0, 0), (48, 0)),
            ((0, 0), (48, 12)),
            ((-48, 35), (48, 35)),
        )
        courses = [
            (
                tuple(RouteNode(point, domain) for point in path),
                shapely.LineString(path),
            )
            for path in paths
        ]
        outline = shapely.box(18, -20, 22, 20)
        tunnel = TerrainTunnel(
            outline,
            shapely.Polygon(),
            np.array([[(18, -20, -6), (22, -20, -6)], [(18, 20, -6), (22, 20, -6)]]),
            profile_triangles(2, 2),
            (0, 1),
            PREFERRED_CLEARANCE,
        )
        window = shapely.box(-40, -20, 40, 40)
        pieces = [line.intersection(window) for _, line in courses]
        [(bed, hardware)] = shared_tunnel_rails(
            pieces,
            courses,
            window,
            shapely.Polygon(),
            (tunnel,),
            lambda xy: np.zeros(len(xy)),
        )
        self.assertTrue(bed.running_axes)
        self.assertTrue(all(window.covers(axis) for axis in bed.running_axes))
        self.assertTrue(
            all(bed.footprint.buffer(1e-6).covers(axis) for axis in bed.running_axes)
        )
        self.assertTrue(any(axis.length >= 80 for axis in bed.running_axes))
        self.assertTrue(all(len(triangles) for _, _, triangles in hardware))

    def test_single_bore_fits_under_a_platform_and_parallel_yard_track(self):
        road = {"class": "secondary"}
        platform = shapely.box(-15, -38, 4, 38)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", shapely.LineString([(-50, 0), (-19, 0)]), road),
                (
                    "transportation",
                    shapely.LineString([(-19, 0), (19, 0)]),
                    road | {"brunnel": "tunnel", "layer": -1},
                ),
                ("transportation", shapely.LineString([(19, 0), (50, 0)]), road),
                ("transportation", shapely.LineString([(-62, 0), (-50, 0)]), road),
                ("transportation", shapely.LineString([(50, 0), (62, 0)]), road),
                (
                    "transportation",
                    shapely.LineString([(10, -45), (10, 45)]),
                    {"class": "rail", "subclass": "rail", "service": "yard"},
                ),
                ("transportation", platform, {"class": "path", "subclass": "platform"}),
            ],
        )
        meshes = assemble(source, 64)
        for x in (-12.0, 0.0, 10.0):
            for y in (-2.5, 0.0, 2.5):
                asphalt = support_height(meshes["road"], (x, y)).min()
                ceiling = support_height(meshes["bridge deck"], (x, y)).min()
                self.assertAlmostEqual(ceiling - asphalt, PREFERRED_CLEARANCE)
                top = "rail ballast" if x == 10.0 else "sidewalk"
                self.assertGreaterEqual(
                    support_height(meshes[top], (x, y)).max() - ceiling, 0.30 - 1e-6
                )
        stations = np.linspace(-61, 61, 489)
        for y in (-2.5, 0, 2.5):
            floor = np.array(
                [support_height(meshes["road"], (x, y)).min() for x in stations]
            )
            grade = abs(np.diff(floor)) / np.diff(stations)
            approach = np.abs((stations[:-1] + stations[1:]) / 2) <= 49
            self.assertLessEqual(grade[approach].max(), 0.08 + 1e-6)
            self.assertLessEqual(grade.max(), GRADE_LIMITS["secondary"] + 1e-6)

    def test_joint_fit_keeps_an_adjacent_road_and_tram_above_opposing_tunnels(self):
        def way(x0, y0, x1, y1, **tags):
            return "transportation", shapely.LineString([(x0, y0), (x1, y1)]), tags

        features = []
        for y, oneway in [(-1.9, 1), (1.9, -1)]:
            tags = {"class": "trunk", "oneway": oneway}
            features += [
                way(-110, y, -27, y, **tags),
                way(-27, y, 27, y, brunnel="tunnel", layer=-1, **tags),
                way(27, y, 110, y, **tags),
            ]
        adjacent = way(27, 6.1, 110, 6.1, **{"class": "trunk", "oneway": -1})
        features += [
            adjacent,
            way(0, -35, 0, 35, **{"class": "primary"}),
            way(4, -35, 4, 35, **{"class": "transit", "subclass": "tram"}),
        ]
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=features)
        domain = shapely.box(-120, -120, 120, 120)
        terrain, quads = terrain_grid(source, 120)

        def fit():
            return plan_road_tunnels(
                features,
                domain,
                (),
                shapely.Polygon(),
                (),
                terrain,
                quads,
                partial(terrain_height, terrain),
            )

        tunnels = fit()
        self.assertEqual(len(tunnels), 2)
        first, second = tunnels
        self.assertFalse(first.footprint.intersects(second.footprint))
        self.assertEqual(dict(first.road_widths)[shapely.normalize(adjacent[1])], 3.2)
        self.assertIsNotNone(first.lift)
        self.assertIsNone(second.lift)
        adjusted = terrain.copy()
        adjusted[first.lift.vertices, 2] += first.lift.displacement
        for tunnel in tunnels:
            np.testing.assert_allclose(
                terrain_height(adjusted, tunnel.points[[0, -1], :, :2].reshape(-1, 2)),
                tunnel.points[[0, -1], :, 2].ravel(),
                atol=1e-6,
            )
            self.assertAlmostEqual(tunnel.clearance, PREFERRED_CLEARANCE)
            self.assertFalse(tunnel.openings.intersects(features[-1][1]))
        adjacent[2]["lanes"] = 2
        self.assertFalse(fit())

    def test_asymmetric_approaches_keep_cover_on_the_mapped_bore(self):
        def height(xy):
            x = xy[:, 0]
            return 8 * np.maximum(1 - (x / 16) ** 2, 0)

        vertices, quads = terrain_grid(SimpleNamespace(height=height), 80)
        faces = terrain_triangles(quads)
        elevation = partial(terrain_height, vertices)
        ground = GroundSections(vertices, quads, elevation, ())
        terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
        bore = shapely.LineString([(-12, 0), (12, 0)])
        left = shapely.LineString([(-12, 0), (-28, 0)])
        right = shapely.LineString([(12, 0), (68, 0)])
        [(route, bore_stations)] = tunnel_routes(bore, ([16], [56]), left, right)
        no_reservation = shapely.Polygon()
        tunnel = fit_tunnel(
            route,
            6.5,
            bore_stations,
            shapely.box(-80, -80, 80, 80),
            no_reservation,
            no_reservation,
            terrain,
            ground,
            elevation,
            (vertices, faces),
            None,
        )
        self.assertIsNotNone(tunnel)
        start, end = tunnel.covered
        self.assertAlmostEqual(tunnel.clearance, PREFERRED_CLEARANCE)
        self.assertLess(tunnel.points[start, 0, 0], -6.5)
        self.assertGreater(tunnel.points[end, 0, 0], 6.5)
        self.assertTrue(tunnel.openings.covers(shapely.Point(20, 0)))

    def test_compact_opposing_bores_keep_separate_portals_and_overlying_track(self):
        def road(y, direction, lanes=None):
            tags = {"class": "trunk", "oneway": direction}
            if lanes is not None:
                tags["lanes"] = lanes
            parts = [
                ((-84, -48), tags),
                ((-48, 0), tags | {"brunnel": "tunnel", "layer": -1}),
                ((0, 48), tags | {"brunnel": "tunnel", "layer": -1}),
                ((48, 84), tags),
            ]
            return [
                ("transportation", shapely.LineString([(a, y), (b, y)]), props)
                for (a, b), props in parts
            ]

        def tracks():
            return (
                "transportation",
                shapely.LineString([(0, -25), (0, 25)]),
                {"class": "rail", "subclass": "rail"},
            )

        source = SimpleNamespace(
            height=lambda xy: 6 * np.maximum(1 - (xy[:, 0] / 39) ** 2, 0),
            features=[*road(-1.9, 1), *road(1.9, -1), tracks()],
        )
        terrain, quads = terrain_grid(source, 90)

        def plan(features):
            return plan_road_tunnels(
                features,
                shapely.box(-90, -90, 90, 90),
                (),
                shapely.Polygon(),
                (),
                terrain,
                quads,
                partial(terrain_height, terrain),
            )

        lower, upper = plan(source.features)
        self.assertGreaterEqual(lower.footprint.distance(upper.footprint), 0.59)
        for bore in (lower, upper):
            self.assertAlmostEqual(bore.clearance, PREFERRED_CLEARANCE)
            self.assertEqual(len(shapely.get_parts(bore.openings)), 2)
            self.assertAlmostEqual(
                np.linalg.norm(bore.points[0, -1, :2] - bore.points[0, 0, :2]), 3.2
            )
            centre = bore.points.mean(axis=1)
            grade = abs(np.diff(centre[:, 2])) / np.linalg.norm(
                np.diff(centre[:, :2], axis=0), axis=1
            )
            self.assertLessEqual(grade.max(), 0.08 + 1e-6)
        model = assemble(source, 90)
        for y in (-1.9, 1.9):
            road_z = support_height(model["road"], (0, y)).min()
            roof_z = support_height(model["bridge deck"], (0, y)).min()
            track_z = support_height(model["rail ballast"], (0, y)).max()
            self.assertAlmostEqual(roof_z - road_z, PREFERRED_CLEARANCE)
            self.assertGreaterEqual(track_z - roof_z, 0.30)
        self.assertFalse(plan([*road(-1.9, 1), *road(1.9, 1), tracks()]))
        self.assertFalse(plan([*road(-1.9, 1), *road(1.9, -1, "2"), tracks()]))

    def test_fit_cover_and_floor_when_flat_ground_cannot_cover_the_tunnel(self):
        road = {"class": "secondary"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", shapely.LineString([(-56, 0), (-19, 0)]), road),
                (
                    "transportation",
                    shapely.LineString([(-19, 0), (19, 0)]),
                    road | {"brunnel": "tunnel", "layer": -1},
                ),
                ("transportation", shapely.LineString([(19, 0), (56, 0)]), road),
                (
                    "transportation",
                    shapely.LineString([(0, -40), (0, 40)]),
                    {"class": "rail", "subclass": "rail"},
                ),
            ],
        )
        terrain, quads = terrain_grid(source, 70)
        [tunnel] = plan_road_tunnels(
            source.features,
            shapely.box(-70, -70, 70, 70),
            [],
            shapely.Polygon(),
            [],
            terrain,
            quads,
            partial(terrain_height, terrain),
        )
        self.assertIsNotNone(tunnel.lift)
        self.assertGreater(max(tunnel.lift.displacement), 0.5)
        self.assertTrue((terrain[:, 2] == 0).all())
        meshes = assemble(source, 70)
        floor = support_height(meshes["road"], (0, 0)).min()
        ceiling = support_height(meshes["bridge deck"], (0, 0)).min()
        ballast = support_height(meshes["rail ballast"], (0, 0)).max()
        self.assertAlmostEqual(ceiling - floor, 4.0)
        self.assertGreaterEqual(ballast - ceiling, 0.3)
        for x in (-57.0, 57.0):
            self.assertAlmostEqual(support_height(meshes["ground"], (x, 0)).max(), 0)

    def test_graph_mouth_approaches_fit_a_tunnel_across_road_class_changes(self):
        def way(points, tags):
            return "transportation", shapely.LineString(points), tags

        source = SimpleNamespace(
            height=lambda xy: 6 * np.maximum(1 - (xy[:, 0] / 39) ** 2, 0),
            features=[
                way([(-48, 0), (48, 0)], {"class": "secondary", "brunnel": "tunnel"}),
                way([(-85, 0), (-48, 0)], {"class": "primary"}),
                way([(48, 0), (85, 0)], {"class": "tertiary"}),
            ],
            road_tunnel_approaches={(-48, 0): (-85, 0), (48, 0): (85, 0)},
        )
        meshes = assemble(source, 90)
        for y in (-2.5, 0.0, 2.5):
            roof = support_height(meshes["bridge deck"], (0, y))
            road = support_height(meshes["road"], (0, y))
            self.assertAlmostEqual(roof.min() - road.min(), PREFERRED_CLEARANCE)
        stations = np.arange(-84, 85, 2)
        floor = [support_height(meshes["road"], (x, 0)).min() for x in stations]
        self.assertLessEqual(np.max(abs(np.diff(floor))) / 2, 0.08 + 1e-6)

    def test_both_mouths_join_the_roads_and_carry_the_surface_road_above(self):
        tag = {"class": "secondary"}
        source = SimpleNamespace(
            height=lambda xy: 6 * np.maximum(1 - (xy[:, 0] / 39) ** 2, 0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000, 111000]),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-48, 0), (48, 0)]),
                    tag | {"brunnel": "tunnel", "layer": -1},
                ),
                ("transportation", shapely.LineString([(-85, 0), (-48, 0)]), tag),
                ("transportation", shapely.LineString([(48, 0), (85, 0)]), tag),
                ("transportation", shapely.LineString([(0, -15), (0, 15)]), tag),
                (
                    "transportation",
                    shapely.LineString([(8, -45), (8, 45)]),
                    {"class": "rail"},
                ),
            ],
        )
        terrain, quads = terrain_grid(source, 90)
        [tunnel] = plan_road_tunnels(
            source.features,
            shapely.box(-90, -90, 90, 90),
            [],
            shapely.Polygon(),
            [],
            terrain,
            quads,
            partial(terrain_height, terrain),
        )
        self.assertEqual(len(shapely.get_parts(tunnel.openings)), 2)
        self.assertFalse(tunnel.openings.intersects(shapely.Point(0, 0)))
        meshes = assemble(source, 90)
        for y in (-2.5, 0, 2.5):
            road = support_height(meshes["road"], (0, y))
            ceiling = support_height(meshes["bridge deck"], (0, y))
            self.assertAlmostEqual(ceiling.min() - road.min(), PREFERRED_CLEARANCE)
            self.assertGreater(road.max(), ceiling.max())
        for x in (7.2475, 8.7525):
            ballast = support_height(meshes["rail ballast"], (x, 0)).max()
            roof = support_height(meshes["bridge deck"], (x, 0)).min()
            rail = support_height(meshes["rail head"], (x, 0)).max()
            self.assertGreater(ballast, roof)
            self.assertAlmostEqual(rail - ballast, 0.18 + 0.172)
        for x in tunnel.points[[0, -1], :, 0].mean(axis=1):
            for y in (-2.5, 0, 2.5):
                self.assertAlmostEqual(
                    support_height(meshes["road"], (x - 0.01, y)).min(), 0
                )
                self.assertAlmostEqual(
                    support_height(meshes["road"], (x + 0.01, y)).min(), 0
                )
