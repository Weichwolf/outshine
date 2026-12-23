import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approach import (
    bridge_approaches,
    earthwork_meshes,
    fit_approach,
)
from outshine.architecture.transport.bridge_contacts import _grid_quads, bank_cuts
from outshine.architecture.transport.bridges import WaterCrossing
from outshine.architecture.transport.tunnel_guards import (
    draw_recessed_walk_guards,
    exposed_wall_crests,
)
from outshine.architecture.transport.walk_wall_guards import (
    WalkGuardSite,
    draw_walk_wall_guards,
    platform_guard_site,
)
from outshine.architecture.transport.water_span import WaterSpan
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import partition_ground
from outshine.terrain.wall_ground import WallGround
from shapely.affinity import affine_transform
from shapely.geometry import LineString, box


class BridgeApproachTest(unittest.TestCase):
    def test_walk_wall_guards_leave_tread_and_late_entrance_open(self):
        footprint = box(0, 0, 12, 4)
        lower = np.array([[[0, 0, 1], [12, 0, 1]]], dtype=float)
        upper = np.array([[[12, 4, 1], [0, 4, 1]]], dtype=float)
        road = box(5, -1, 6, 0)
        entrance = box(7, -1, 9, 1)
        ports = LineString([(0, 0), (0, 4)])
        site = WalkGuardSite(
            footprint,
            ports,
            road,
            ((lower, np.zeros((1, 2))), (upper, np.full((1, 2), 2.0))),
        )
        meshes = MeshBuffers()
        draw_walk_wall_guards(meshes, site, entrance, lambda xy: np.full(len(xy), 2.0))
        for name, limit in (("bridge metal", 1.0), ("painted iron", 2.0)):
            points, faces = map(np.asarray, meshes[name])
            self.assertGreater(points[:, 2].max(), limit + 0.95)
            self.assertLess(points[:, 2].min(), limit)
            self.assertTrue((points[:, 0] > 9).any())
            projected = shapely.polygons(points[faces, :2])
            valid = shapely.area(projected) > 1e-10
            occupied = shapely.union_all((footprint, road, entrance))
            self.assertLess(
                shapely.area(shapely.intersection(projected[valid], occupied)).max(),
                1e-8,
            )
        post_points = np.asarray(meshes["bridge metal"][0])
        balusters = post_points[np.isclose(post_points[:, 2], 1.08)]
        self.assertGreater(len(np.unique(balusters[:, 0])), 12)

    def test_walk_guard_keeps_the_open_side_opposite_a_facade(self):
        low = np.array([[[0, 0, 1], [12, 0, 1]]], dtype=float)
        high = np.array([[[12, 4, 1], [0, 4, 1]]], dtype=float)
        empty = shapely.Polygon()
        site = WalkGuardSite(
            box(0, 0, 12, 4),
            empty,
            empty,
            ((low, np.zeros((1, 2))), (high, np.full((1, 2), 2.0))),
        )
        for y, absent, present in (
            (-0.04, "bridge metal", "painted iron"),
            (4.04, "painted iron", "bridge metal"),
        ):
            meshes = MeshBuffers()
            meshes.add(
                "wall",
                [(0, y, 0), (12, y, 0), (12, y, 4), (0, y, 4)],
                [(0, 1, 2), (0, 2, 3)],
            )
            draw_walk_wall_guards(meshes, site, empty, lambda xy: np.full(len(xy), 2.0))
            self.assertNotIn(absent, meshes)
            self.assertIn(present, meshes)

    def test_platform_guard_leaves_boarding_stairs_walls_and_supported_walks_clear(
        self,
    ):
        platform = SimpleNamespace(
            footprint=box(0, 0, 20, 3),
            boarding_edges=(LineString([(8, 0), (12, 0)]),),
            landings=(SimpleNamespace(edge=np.array([[5, 0], [6, 0]])),),
        )
        deck = np.array([[[0, 0, 2.0], [20, 0, 2.0]]])
        self.assertIsNone(platform_guard_site(platform, [(deck, deck - [0, 0, 0.2])]))
        site = platform_guard_site(platform, [(deck, deck - [0, 0, 2])])
        meshes = MeshBuffers()
        meshes.add(
            "wall",
            [(0, -0.1, 0), (3, -0.1, 0), (3, -0.1, 4), (0, -0.1, 4)],
            [(0, 1, 2), (0, 2, 3)],
        )

        def adjacent(xy):
            x = xy[:, 0]
            return np.where((14 <= x) & (x <= 17), 2, 0)

        draw_walk_wall_guards(meshes, site, shapely.Polygon(), adjacent)
        points, faces = map(np.asarray, meshes["bridge metal"])
        self.assertLessEqual(points[:, 1].max(), 1e-6)
        segments = points[faces, 0]
        for x in (1, 5.5, 10, 15):
            self.assertFalse(((segments.min(1) < x) & (segments.max(1) > x)).any())
        for x in (4, 7, 13, 18):
            self.assertTrue(((segments.min(1) < x) & (segments.max(1) > x)).any())

    def test_recessed_guard_checks_the_whole_width_below_a_deck(self):
        footprint = box(0, 0, 12, 4)
        x = np.arange(13)
        rim = np.c_[x, np.zeros(len(x)), np.ones(len(x))]
        crest = np.stack((rim[:-1], rim[1:]), axis=1)
        tread = crest - [0, 0, 1]
        high = np.array([[0, -1, 2.2], [12, -1, 2.2], [12, 1, 2.2], [0, 1, 2.2]])
        low = np.array(
            [[4.2, -0.2, 1.98], [7.8, -0.2, 1.98], [7.8, -0.1, 1.98], [4.2, -0.1, 1.98]]
        )
        panels = np.concatenate(
            (high[[[0, 1, 2], [0, 2, 3]]], low[[[0, 1, 2], [0, 2, 3]]])
        )
        ceiling = WallGround.from_triangles(panels)
        self.assertAlmostEqual(
            ceiling.minimum(LineString([(5, -0.07), (6, -0.07)])), 2.2
        )
        meshes = MeshBuffers()
        draw_recessed_walk_guards(
            meshes,
            tread,
            crest,
            footprint,
            LineString(),
            shapely.Polygon(),
            lambda xy: np.ones(len(xy)),
            soffit=ceiling.minimum,
        )
        points, faces = map(np.asarray, meshes["painted iron"])
        self.assertTrue((points[:, 0] < 4).any() and (points[:, 0] > 8).any())
        projected = shapely.polygons(points[faces, :2])
        self.assertFalse(
            shapely.intersects(projected, shapely.Polygon(low[:, :2])).any()
        )

    def test_stacked_wall_ends_do_not_invent_a_sloping_rail(self):
        crest = np.array([[[0.0, 0, 1], [1, 0, 1]], [[1, 0, 2], [2, 0, 2]]])
        runs = exposed_wall_crests(crest - [0, 0, 1], crest, box(0, 0, 2, 2))
        self.assertEqual(len(runs), 2)
        for run in runs:
            self.assertEqual(np.ptp(np.asarray(run.coords)[:, 2]), 0)

    def test_overlapping_wall_panels_form_one_guard_per_exposed_rim(self):
        x = np.array([[0, 0.3], [0.300008, 0.6], [0.4, 0.9], [0.9, 1.2], [2, 3]])
        crest = np.stack((x, np.zeros_like(x), 1 + x * 0.05), axis=2)
        tread = crest.copy()
        tread[:, :, 2] -= 1
        footprint = box(0, 0, 3, 2)
        for order in (slice(None), slice(None, None, -1)):
            runs = exposed_wall_crests(tread[order], crest[order], footprint)
            np.testing.assert_allclose(sorted(shapely.length(runs)), [1, 1.2])
            meshes = MeshBuffers()
            draw_recessed_walk_guards(
                meshes,
                tread[order],
                crest[order],
                footprint,
                shapely.Polygon(),
                shapely.Polygon(),
                lambda xy: 1 + xy[:, 0] * 0.05,
            )
            xyz, faces = map(np.asarray, meshes["painted iron"])
            panels = shapely.polygons(xyz[faces, :2])
            axis = LineString([(0, -0.07), (3, -0.07)])
            metal = shapely.union_all(panels[shapely.area(panels) > 0])
            self.assertTrue(metal.covers(axis.difference(box(1.2, -1, 2, 0))))
            self.assertFalse(metal.intersects(box(1.21, -1, 1.99, 0)))

    def test_recessed_walk_guards_the_high_rim_and_preserves_access(self):
        footprint = box(0, 0, 12, 4)
        ports = shapely.MultiLineString([[(0, 0), (0, 4)], [(12, 0), (12, 4)]])
        ramp = SimpleNamespace(
            retaining_edge=footprint.boundary.difference(ports),
            heights=lambda points: np.zeros(len(points)),
        )
        support = lambda xy: 1 - xy[:, 1] * 0.19
        x = np.arange(0, 13, 3)
        xy = np.column_stack((np.tile(x, 2), np.repeat((0, 4), len(x))))
        points = np.c_[xy, support(xy)]
        i = np.arange(len(x) - 1)
        indices = np.vstack(
            (np.c_[i, i + 1, i + len(x)], np.c_[i + 1, i + len(x) + 1, i + len(x)])
        )
        walls = []
        list(earthwork_meshes(points, indices, ramp, "sidewalk", wall_sections=walls))
        [(tread, crest)] = walls
        road = box(5, -1, 7, 1)
        meshes = MeshBuffers()
        draw_recessed_walk_guards(meshes, tread, crest, footprint, ports, road, support)
        vertices, triangles = map(np.asarray, meshes["painted iron"])
        self.assertTrue(np.isfinite(vertices).all())
        self.assertTrue((vertices[:, 1] < 0).all())
        self.assertGreater(vertices[:, 2].max(), 1.95)
        self.assertLess(vertices[:, 2].min(), 1.0)
        self.assertTrue((vertices[:, 0] < 5).any() and (vertices[:, 0] > 7).any())
        parts = shapely.polygons(vertices[triangles, :2])
        self.assertFalse(shapely.intersects(parts, road).any())
        self.assertFalse(shapely.intersects(parts, footprint).any())
        self.assertFalse(shapely.dwithin(parts, ports, 0.05).any())

    def test_regional_bank_windows_match_closed_quad_scan_across_seams(self):
        east = np.array([-5., -2., 0., 1., 6.])
        north = np.array([7., 2., 1., -1., -4., -6.])
        x, y = np.meshgrid(east, north)
        vertices = np.column_stack((x.ravel(), y.ravel(), (4 + x * .25).ravel()))
        a = np.arange(x.size).reshape(x.shape)[:-1, :-1]
        quads = np.stack((a, a + len(east), a + len(east) + 1, a + 1), axis=-1)
        outside = np.ones(a.shape, dtype=bool)
        outside[2, 1:3] = False
        grid = east, north, outside
        cells = vertices[quads[outside], :2]
        for bounds in [(-2, -1, 1, 2), (0, 1, 0, 1), (-4, -3, 4, 1.5), (6, -6, 9, -5), (7, 1, 8, 2)]:
            low, high = np.reshape(bounds, (2, 2))
            hits = (cells.max(axis=1) >= low).all(axis=1) & (cells.min(axis=1) <= high).all(axis=1)
            np.testing.assert_array_equal(_grid_quads(quads, grid, bounds), quads[outside][hits])

        extent = box(-5, -6, 6, 7)
        span = WaterSpan(np.array([-5, 0]), np.array([1, 0]), 11, 3, 0)
        decks = [box(-6, -2, 4, 2), box(-1, -.5, 0, .5), box(8, 0, 9, 1)]
        crossings = [WaterCrossing(deck, span, deck, 1) for deck in decks]
        [expected] = bank_cuts(vertices, quads[outside], crossings, extent)
        [actual] = bank_cuts(vertices, quads, crossings, extent, grid=grid)
        self.assertEqual(actual.footprint, expected.footprint)
        self.assertEqual(actual.retaining_edge, expected.retaining_edge)

    def test_wall_samples_only_distinct_retained_endpoints(self):
        ground = np.array([[0.0, 0, 0], [1, 0, 0], [2, 0, 0], [1, 1, 0]])
        faces = np.array([[0, 1, 3], [1, 2, 3]])
        cut = SimpleNamespace(
            retaining_edge=shapely.LineString([(0, 1e-6), (2, 1e-6)]),
            heights=lambda points: points[:, 2] + 4,
        )
        samples = []

        def rim_height(points):
            samples.extend(points[:, 0])
            return points[:, 0] + 1

        sections = []
        top, wall = earthwork_meshes(
            ground, faces, cut, "ground", rim_height, wall_sections=sections
        )
        self.assertCountEqual(samples, [0, 1, 2])
        np.testing.assert_array_equal(top[1][:, 2], [4, 4, 4, 4])
        np.testing.assert_array_equal(sections[0][1][:, :, 2], [[1, 2], [2, 3]])
        np.testing.assert_array_equal(wall[1][:, 2], [4, 4, 2, 1, 4, 4, 3, 2])

    def test_bank_cut_builds_wall_at_deck_edge_and_leaves_tile_seam_open(self):
        extent = box(0, 0, 2, 2)
        deck = box(0, 0.5, 4, 1.5)
        span = WaterSpan(np.array([0, 1]), np.array([1, 0]), 4, 3, 0)
        crossing = WaterCrossing(deck, span, deck, 1)
        vertices = np.array([[0, 0, 4], [2, 0, 4], [2, 2, 4], [0, 2, 4]])
        quads = np.array([[0, 1, 2, 3]])
        [cut] = bank_cuts(vertices, quads, [crossing], extent)
        products = partition_ground(
            vertices, quads, np.array([0]), {0: "ground", 1: "cut"}, {1: cut.footprint}
        )
        _, points, faces = next(p for p in products if p[0] == "cut")
        _, (_, wall, triangles) = earthwork_meshes(points, faces, cut, "ground")
        self.assertGreater(len(triangles), 0)
        self.assertFalse(np.any(np.all(wall[triangles, 0] == 2, axis=1)))
        self.assertTrue(np.any(wall[:, 1] == 0.5))
        self.assertTrue(np.any(wall[:, 1] == 1.5))

    def test_bank_cut_exposes_a_buried_deck_without_cutting_the_lower_route(self):
        extent = box(0, 0, 4, 2)
        span = WaterSpan(np.array([0, 1]), np.array([1, 0]), 4, 3, 0)
        crossing = WaterCrossing(extent, span, extent, 1)
        vertices = np.array([[0, 0, 0], [4, 0, 4], [4, 2, 4], [0, 2, 0]])
        [cut] = bank_cuts(vertices, [[0, 1, 2, 3]], [crossing], extent)
        self.assertFalse(cut.footprint.covers(shapely.Point(2, 1)))
        self.assertTrue(cut.footprint.covers(shapely.Point(3.5, 1)))
        self.assertAlmostEqual(cut.heights(np.array([[3.5, 1, 3.5]]))[0], 2.88)

    def test_retaining_faces_keep_the_joined_carriageway_open(self):
        extent = box(-2, -8, 2, 8)
        deck = box(-60, -8, 0, 8)
        span = WaterSpan(np.array([-60, 0]), np.array([1, 0]), 60, 3, 0)
        crossing = WaterCrossing(deck, span, box(-60, -3.5, 0, 3.5), 1)
        route = LineString([(0, 0), (120, 0)])
        terrain = lambda xy: np.full(len(xy), 6.0)
        approach = fit_approach(route, deck, span, terrain, 7, 80)
        self.assertIsNotNone(approach)
        vertices = np.array([[-2, -8, 6], [2, -8, 6], [2, 8, 6], [-2, 8, 6]])
        quads = np.array([[0, 1, 2, 3]])
        [cut] = bank_cuts(vertices, quads, [crossing], extent, approaches=[approach])
        work = {"cut": cut, "approach": approach}
        products = partition_ground(
            vertices,
            quads,
            np.array([0]),
            {0: "ground", 1: "cut", 2: "approach"},
            {1: cut.footprint, 2: approach.footprint},
        )
        flanks = 0
        for name, points, faces in products:
            if name not in work:
                continue
            for material, wall, indices in earthwork_meshes(
                points, faces, work[name], "road"
            ):
                if material != "bridge deck":
                    continue
                triangles = wall[indices]
                mouth = triangles[np.all(np.isclose(triangles[:, :, 0], 0), axis=1)]
                bounds = mouth[:, :, 1]
                self.assertFalse(
                    np.any((bounds.min(axis=1) < 3.49) & (bounds.max(axis=1) > -3.49))
                )
                flanks += len(mouth)
        self.assertGreater(flanks, 0)

    def test_oblique_deck_contact_uses_the_whole_carrying_edge(self):
        along = np.array([0.77772399, 0.62860591])
        along /= np.linalg.norm(along)
        east, north = along
        origin = np.array([205.69, -308.65])
        transform = (east, -north, north, east, *origin)
        deck = affine_transform(box(-50, -8, 0, 8), transform)
        line = affine_transform(LineString([(0.09, 0), (110, 0)]), transform)
        span = WaterSpan(origin - 50 * along, along, 50, 3.5, 0.01)
        approach = fit_approach(
            line, deck, span, lambda xy: np.full(len(xy), 2.0), 7, 90
        )
        self.assertIsNotNone(approach)
        self.assertAlmostEqual(approach.mouth_edge.length, 7)
        points = np.array(approach.mouth_edge.coords)
        np.testing.assert_allclose(
            approach.heights(np.column_stack((points, np.zeros(len(points))))),
            span.height(points),
        )

    def test_tagged_exit_does_not_cut_the_through_carriageway_short(self):
        deck = box(0, -8, 50, 8)
        span = WaterSpan(np.array([0, 0]), np.array([1, 0]), 50, 4, 0)
        features = [
            ("transportation", LineString(points), tags)
            for points, tags in [
                ([(50, 0), (64, 0)], {"class": "motorway"}),
                ([(64, 0), (165, 0)], {"class": "motorway"}),
                ([(64, 0), (94, 15)], {"class": "motorway", "ramp": 1}),
            ]
        ]
        [approach] = bridge_approaches(
            [(deck, span)], features, lambda xy: np.zeros(len(xy)), box(0, 20, 50, 30)
        )
        self.assertGreater(approach.profile.length_m, 50)
        np.testing.assert_allclose(approach.direction, [1, 0])

    def test_matching_ground_route_gets_a_bounded_profile_at_the_mapped_deck_edge(self):
        deck = box(0, -6, 50, 6)
        water = box(5, -100, 45, 100)
        span = WaterSpan(np.array([0, 0]), np.array([1, 0]), 50, 4, 0.01)
        features = [
            ("transportation", LineString([(50.2, 0), (145, 0)]), {"class": "primary"}),
            (
                "transportation",
                LineString([(50.2, 6), (50.2, 30)]),
                {"class": "primary"},
            ),
            (
                "transportation",
                LineString([(50.2, 4), (145, 4)]),
                {"class": "primary", "brunnel": "tunnel"},
            ),
        ]
        terrain = lambda xy: 7 + 0.003 * xy[:, 0]
        approaches = bridge_approaches([(deck, span)], features, terrain, water)
        self.assertEqual(len(approaches), 1)
        approach = approaches[0]
        self.assertAlmostEqual(approach.mouth_edge.length, 7)
        self.assertEqual(approach.footprint.intersection(deck).area, 0)
        self.assertAlmostEqual(
            approach.deck_contact.intersection(approach.footprint).length,
            approach.mouth_edge.length,
        )
        start, end = (
            approach.mouth_edge.bounds[0],
            approach.origin[0] + approach.profile.length_m,
        )
        points = np.array([[start, -3.5], [start, 3.5], [end, 2]])
        ground = np.c_[points, terrain(points)]
        self.assertTrue(np.allclose(approach.heights(ground), [4.5, 4.5, ground[2, 2]]))
        self.assertLessEqual(approach.profile.grade_bound, 0.08)
