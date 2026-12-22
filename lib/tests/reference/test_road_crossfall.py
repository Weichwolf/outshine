import unittest

import numpy as np
import shapely
from outshine.architecture.transport.crown_constraints import (
    CrownConstraints,
    crown_constraints,
)
from outshine.architecture.transport.road_crossfall import (
    GROUND,
    METRES_PER_CELL,
    WORLD_METRES,
    MercatorTile,
    _road_owners,
    _support_nodes,
    _support_weight,
    geodetic,
    grade_crossfall,
)
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_tiles import WORLD_CELLS
from outshine.world.crown_surface import CrownPatch, CrownSurface
from outshine.world.road_terrain import _reservations, _reserved_feature


class RoadCrossfallTest(unittest.TestCase):
    def setUp(self):
        self.tile = MercatorTile((16, 8318, 32768))
        self.shape = (129, 129)
        self.origin = np.array(
            (self.tile.west + self.tile.span, 32768.5 * self.tile.span)
        )

    def road(self, *points, kind="primary"):
        cells = np.rint((np.array(points) + self.origin) / METRES_PER_CELL).astype(int)
        return RoutePath(
            ((14, 0, 0), 0),
            RouteAttributes(kind, GROUND, (1, -1), frozenset(), (("class", kind),)),
            tuple(RouteNode((int(x) % WORLD_CELLS, int(y)), GROUND) for x, y in cells),
        )

    def height(self, xy):
        east, south = np.moveaxis(xy - self.origin, -1, 0)
        east = (east + WORLD_METRES / 2) % WORLD_METRES - WORLD_METRES / 2
        return 200 + 0.04 * east + 0.40 * south

    def ground(self, tile, graph, reserved=(), absent=()):
        xy, _ = tile.grid(self.shape)
        raw = self.height(xy).reshape(self.shape)
        _, latitude = geodetic(xy.reshape(*self.shape, 2)[:, 0])
        crown, _ = grade_crossfall(
            tile, latitude, raw, graph, self.height, reserved, absent
        )
        return xy.reshape(*self.shape, 2) - self.origin, raw, crown

    def test_grid_owners_match_nearest_with_ties_and_dense_diagonals(self):
        xy, _ = self.tile.grid((19, 23))
        start, end = xy[0], xy[-1]
        centre = xy[9 * 23 + 11]
        segments = np.array([
            [start, end], [end, start],
            [centre + (-30, 0), centre + (30, 0)],
            [start + (0, 16), start + (10, 16)],
        ])
        for lines in (segments, np.tile(segments, (18, 1, 1)), segments + 1000):
            tree = shapely.STRtree(shapely.linestrings(lines))
            actual, owners = _road_owners(xy, 23, lines, tree, 16.)
            (rows, ways), distances = tree.query_nearest(
                shapely.points(xy), max_distance=16., return_distance=True,
            )
            expected = np.full(len(xy), len(lines))
            within = distances <= 16.
            np.minimum.at(expected, rows[within], ways[within])
            keep = np.flatnonzero(expected < len(lines))
            np.testing.assert_array_equal(actual, keep)
            np.testing.assert_array_equal(owners, expected[keep])

    def test_combined_support_keeps_nearest_node_or_reserved_footprint(self):
        xy, _ = self.tile.grid((91, 105))
        nodes = xy[::211]
        obstacles = [shapely.box(*xy[100], *xy[2000])]
        scale = np.linspace(0.6, 0.8, len(xy))
        expected = _support_weight(xy, scale, 3., [*obstacles, *shapely.points(nodes)], 10., 18.)
        actual = _support_weight(xy, scale, 3., obstacles, 10., 18., nodes)
        np.testing.assert_array_equal(actual, expected)

    def test_zero_slope_weights_skip_obstacle_construction(self):
        road = self.road((-240, 0), (80, 0))
        graph = RouteGraph((road,), (), (), (), ())
        xy, _ = self.tile.grid(self.shape)
        _, latitude = geodetic(xy.reshape(*self.shape, 2)[:, 0])
        solved = np.full(self.shape, 200.)

        def obstacles():
            self.fail("unexpected reservation lookup")
            yield

        for along, across in ((.03, .04), (.5, .35)):
            def elevation(points, along=along, across=across):
                east, south = np.moveaxis(points - self.origin, -1, 0)
                return 200 + along * east + across * south

            result, constraints = grade_crossfall(
                self.tile, latitude, solved, graph, elevation, obstacles(),
            )
            np.testing.assert_array_equal(result, solved)
            self.assertIsNone(constraints)

    def test_shared_seam_keeps_crown_and_longitudinal_grade(self):
        graph = RouteGraph((self.road((-120, 0), (0, 0), (120, 0)),), (), (), (), ())
        xy, raw, crown = self.ground(self.tile, graph)
        east = MercatorTile((16, 8319, 32768))
        _, _, adjacent = self.ground(east, graph)
        np.testing.assert_allclose(crown[:, -1], adjacent[:, 0], atol=1e-8, rtol=0)
        self.assertGreater(abs(raw[63, -1] - raw[64, -1]), 1.5)
        self.assertLess(abs(crown[63, -1] - crown[64, -1]), 0.13)
        run = np.diff(xy[64, -12:, 0])
        np.testing.assert_allclose(np.diff(crown[64, -12:]) / run, 0.04, atol=1e-7)
        np.testing.assert_array_equal(crown[:40], raw[:40])

    def test_crown_preserves_a_road_cut_through_a_hillside(self):
        graph = RouteGraph((self.road((-240, 0), (-40, 0)),), (), (), (), ())
        xy, _ = self.tile.grid(self.shape)
        _, latitude = geodetic(xy.reshape(*self.shape, 2)[:, 0])
        east = (xy[:, 0] - self.origin[0]).reshape(self.shape)
        cut = 198 + 0.04 * east
        crown, _ = grade_crossfall(self.tile, latitude, cut, graph, self.height)
        middle = (east[64] > -210) & (east[64] < -70)
        np.testing.assert_allclose(crown[64, middle], cut[64, middle], atol=1e-7)
        self.assertTrue(np.all(crown[63, middle] < cut[63, middle]))
        self.assertTrue(np.all(crown[65, middle] < cut[65, middle]))

    def test_crown_constraints_reject_a_new_lateral_violation(self):
        x, y = np.meshgrid(np.arange(5), np.arange(5))
        xy = np.c_[x.ravel(), y.ravel()]
        constraints = crown_constraints(
            xy,
            np.zeros(5),
            np.zeros((5, 5)),
            0.20 * y,
            np.array([[[0.0, 2.0], [4.0, 2.0]]]),
            np.array([3.0]),
            np.array([0.12]),
        )
        self.assertIsNotNone(constraints)
        self.assertTrue(np.all(constraints.lower <= 0))
        self.assertTrue(np.all(constraints.upper >= 0))
        self.assertTrue(
            np.any(constraints.coefficients.sum(axis=1) > constraints.upper)
        )

    def test_junctions_reserved_ground_and_unknown_neighbours_stay_fixed(self):
        main = self.road((-210, 0), (-65, 0), (150, 0))
        trail = self.road((-65, 0), (-65, 60), kind="path")
        graph = RouteGraph((trail, main), (), (), (), ())
        reserve = shapely.box(-125, -3, -120, 3)
        missing = shapely.box(-15, -40, -5, 40)
        objects = [
            shapely.transform(shape, lambda xy: xy + self.origin)
            for shape in (reserve, missing)
        ]
        xy, raw, crown = self.ground(self.tile, graph, [objects[0]], [objects[1]])
        for contact in (-122, -65, -7):
            mask = (np.abs(xy[..., 0] - contact) < 5) & (np.abs(xy[..., 1]) < 6)
            self.assertTrue(mask.any())
            np.testing.assert_array_equal(crown[mask], raw[mask])
        mask = (np.abs(xy[..., 0] + 170) < 5) & (np.abs(xy[..., 1]) < 6)
        self.assertGreater(np.max(np.abs(crown[mask] - raw[mask])), 1.0)

    def test_overlapping_ways_without_a_shared_osm_vertex_keep_the_crossing(self):
        main = self.road((-180, 0), (100, 0))
        other = self.road((-60, -60), (-60, 60))
        graph = RouteGraph((main, other), (), (), (), ())
        xy, raw, crown = self.ground(self.tile, graph)
        crossing = (np.abs(xy[..., 0] + 60) < 5) & (np.abs(xy[..., 1]) < 5)
        self.assertTrue(crossing.any())
        np.testing.assert_array_equal(crown[crossing], raw[crossing])

    def test_overlapping_building_parts_reserve_each_footprint(self):
        shell = shapely.box(-12, -9, 12, 9)
        tower = shapely.box(-3, -5, 3, 5)
        grouped = shapely.MultiPolygon((shell, tower))
        self.assertFalse(grouped.is_valid)
        parts = tuple(_reservations((("building", grouped, {}),)))
        self.assertEqual(parts, (shell, tower))
        self.assertTrue(shapely.union_all(parts).covers(shapely.Point(0, 0)))

    def test_bend_batch_wraps_each_arm_and_keeps_distinct_junctions(self):
        self.origin[0] = WORLD_METRES
        straight = self.road((-80, 0), (0, 0), (80, 0))
        bend = self.road((-80, 40), (0, 40), (80, 80))
        spur = self.road((0, 0), (0, -60), kind="path")
        junctions, bends, _ = _support_nodes(RouteGraph((straight, bend), (), (), (), ()))
        self.assertEqual(bends, [bend.nodes[1].point])
        self.assertNotIn(straight.nodes[1].point, junctions)
        graph = RouteGraph((straight, bend, spur), (), (), (), ())
        junctions, bends, _ = _support_nodes(graph)
        self.assertIn(straight.nodes[1].point, junctions)
        self.assertEqual(bends, [bend.nodes[1].point])

    def test_reservation_batches_preserve_order_repairs_and_road_masks(self):
        shell = shapely.box(0, 0, 5, 5)
        wing = shapely.box(8, 0, 10, 3)
        broken = shapely.Polygon([(12, 0), (15, 3), (12, 3), (15, 0)])
        line = shapely.LineString([(0, 10), (10, 10)])
        features = [
            ("building", shapely.MultiPolygon([shell, wing]), {}),
            ("building", broken, {}),
            ("transportation", line, {"class": "minor"}),
            ("transportation", line, {"class": "rail"}),
            ("water", shapely.box(20, 20, 30, 30), {}),
            ("building", shell, {}),
        ]
        mask = shapely.box(5, 0, 12, 20)
        expected = [
            part for i, feature in enumerate(features)
            for part in _reservations([feature], joints={0: mask} if i == 3 else None)
        ]
        self.assertEqual(list(_reservations(features, joints={3: mask})), expected)
        selected = [f for f in features if _reserved_feature(f[0], f[2])]
        self.assertEqual(selected, features[:2] + features[3:])
        self.assertEqual(list(_reservations(selected)), list(_reservations(features)))

    def test_sharp_bend_preserves_the_original_support_until_a_curve_is_fit(self):
        road = self.road((-190, 0), (-80, 0), (80, -85))
        graph = RouteGraph((road,), (), (), (), ())
        xy, raw, crown = self.ground(self.tile, graph)
        bend = (np.abs(xy[..., 0] + 80) < 15) & (np.abs(xy[..., 1]) < 15)
        np.testing.assert_array_equal(crown[bend], raw[bend])
        straight = (np.abs(xy[..., 0] + 133) < 3) & (np.abs(xy[..., 1] + 5) < 3)
        self.assertGreater(np.max(np.abs(crown[straight] - raw[straight])), 1.0)

    def test_road_crown_crosses_the_antimeridian(self):
        self.origin[0] = WORLD_METRES
        west = MercatorTile((16, 65535, 32768))
        east = MercatorTile((16, 0, 32768))
        graph = RouteGraph((self.road((-120, 0), (0, 0), (120, 0)),), (), (), (), ())
        _, _, left = self.ground(west, graph)
        _, _, right = self.ground(east, graph)
        np.testing.assert_allclose(left[:, -1], right[:, 0], atol=1e-8, rtol=0)
        self.assertLess(abs(left[63, -1] - left[64, -1]), 0.13)


class CrownSurfaceTest(unittest.TestCase):
    def test_requested_vertices_expand_only_their_connected_components(self):
        west, east = (2, 1, 1), (2, 2, 1)
        zero = np.zeros((3, 3))
        target = zero.copy()
        target[1, :] = 1
        left = CrownPatch(
            zero, target,
            CrownConstraints(
                np.array([[3, 4, 5]]), np.array([[0., -1., 1.]]),
                np.array([-.2]), np.array([.2]),
            ),
        )
        target = zero.copy()
        target[1, 0] = 1
        right = CrownPatch(
            zero, target,
            CrownConstraints(
                np.array([[3, 4, 5]]), np.array([[1., 0., 0.]]),
                np.array([-.3]), np.array([.3]),
            ),
        )
        patches = {west: left, east: right}
        expected = CrownSurface(4, 2, patches.get).fit(west, left)
        visited = set()

        def fetch(key):
            visited.add(key)
            return patches.get(key)

        surface = CrownSurface(4, 2, fetch)
        # The requested centre depends on the east seam. The independent
        # western border should wait for a later request reaching that side.
        indices = np.array([[4, 4], [1, 7]])
        result = surface.fit(west, left, indices)
        np.testing.assert_array_equal(result, expected.ravel()[indices])
        self.assertAlmostEqual(result[0, 0], .5)
        self.assertEqual(visited, {west, east})
        np.testing.assert_array_equal(surface.fit(west, left), expected)
        self.assertIn((2, 0, 1), visited)

    def test_opposite_tiles_fit_one_shared_height_and_preserve_both_slopes(self):
        zero = np.zeros((3, 3))
        left_target = zero.copy()
        right_target = zero.copy()
        left_target[1] = (0, 1, 1)
        right_target[1] = (1, 0.5, 0)
        left = CrownPatch(
            zero,
            left_target,
            CrownConstraints(
                np.array([[3, 4, 5]]),
                np.array([[0, -1, 1]]),
                np.array([-0.2]),
                np.array([0.2]),
            ),
        )
        right = CrownPatch(
            zero,
            right_target,
            CrownConstraints(
                np.array([[3, 4, 5]]),
                np.array([[-1, 0.5, 0]]),
                np.array([-0.2]),
                np.array([0.2]),
            ),
        )
        for west, east in (((2, 1, 1), (2, 2, 1)), ((2, 3, 1), (2, 0, 1))):
            with self.subTest(west=west):
                patches = {west: left, east: right}
                first = CrownSurface(4, 2, patches.get).fit(west, left)
                second = CrownSurface(4, 2, patches.get).fit(east, right)
                np.testing.assert_allclose(first[1], (0, 0.9, 0.7), atol=1e-10)
                np.testing.assert_allclose(second[1], (0.7, 0.5, 0), atol=1e-10)
                np.testing.assert_array_equal(first[:, -1], second[:, 0])
                self.assertFalse(
                    CrownSurface(4, 2, {west: left}.get).fit(west, left).any()
                )
