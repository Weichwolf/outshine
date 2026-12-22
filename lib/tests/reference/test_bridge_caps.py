import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_caps import (
    LayeredRoadCaps,
    RoadCapJoints,
    road_cut_walls,
)
from outshine.architecture.transport.bridges import (
    GUARD_POST_HALF_WIDTH_M,
    GUARD_POST_SPACING_M,
    _guard_bars,
    _guard_posts,
    retaining_edge_guards,
    slab,
)
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap
from outshine.geometry.polygons import polygons
from outshine.terrain.forest_roadside import clear_paved_approaches
from outshine.terrain.support_products import SupportProducts


class GuardPostTests(unittest.TestCase):
    def test_retaining_guards_keep_each_segments_grade_and_clipped_ends(self):
        run = shapely.LineString([(0, 0, 2), (3, 0, 3), (3, 4, 1)])
        pavement = shapely.union_all([
            shapely.box(-1, 0, 3, 5),
            shapely.box(1, -0.1, 1.2, 0.1),
            shapely.box(2.9, 2, 3.015, 2.2),
        ])
        expected, actual = MeshBuffers(), MeshBuffers()
        retaining_edge_guards(actual, pavement, [run])
        half = GUARD_POST_HALF_WIDTH_M
        stations = np.linspace(half, 7 - half, int(np.ceil(7 / GUARD_POST_SPACING_M)) + 1)
        segments = [
            (np.array([0., 0.]), np.array([1., 0.]), 0, 3, lambda xy: 2 + xy[:, 0] * (1 / 3)),
            (np.array([3., 0.]), np.array([0., 1.]), 3, 7, lambda xy: 3 - xy[:, 1] * 0.5),
        ]
        for start, along, lo, hi, height in segments:
            _guard_bars(expected, pavement, start, start + along * (hi - lo), height, True)
        for start, along, lo, hi, height in segments:
            offsets = stations[(stations > lo) & (stations <= hi)] - lo
            _guard_posts(expected, pavement, start + offsets[:, None] * along, along, height, True, 1.21)
        for got, want in zip(actual["bridge metal"], expected["bridge metal"], strict=True):
            np.testing.assert_array_equal(got, want)

    def test_sloping_posts_preserve_caps_sides_and_clipped_seats_in_order(self):
        positions = np.column_stack((np.arange(9.), np.zeros(9)))
        along = np.array([1., 0.])
        half = 0.036
        pavement = shapely.union_all([
            shapely.box(1.99, -0.06, 2.01, 0.01),
            shapely.box(3., -0.02, 3.1, 0.01),
            shapely.box(3.9, -0.06, 4.1, 0.01),
            shapely.box(5.99, -0.025, 6.01, -0.01),
        ])

        def height(xy):
            return 3. + xy[:, 0] * 0.1 - xy[:, 1] * 0.05

        for side in (False, True):
            expected, actual = MeshBuffers(), MeshBuffers()
            for x, y in positions:
                if side:
                    seat = shapely.Polygon([
                        (x - half, y), (x + half, y), (x + half, y - half), (x - half, y - half),
                    ]).difference(pavement)
                else:
                    seat = shapely.box(x - half, y - half, x + half, y + half)
                for base in polygons(seat):
                    slab(expected, "bridge metal", base, lambda xy: height(xy) + 1.05, 1.21)
            _guard_posts(actual, pavement, positions, along, height, side, 1.21, half=half)
            for got, want in zip(actual["bridge metal"], expected["bridge metal"], strict=True):
                np.testing.assert_array_equal(got, want)


class RoadCapJointTests(unittest.TestCase):
    def test_overlapping_outline_and_lanes_continue_crowned_approach(self):
        vertices = np.array(
            [[x, y, 0.2 * (1 - abs(x))] for x in (-1, 0, 1) for y in (-1, 0)]
        )
        faces = np.array([[0, 2, 1], [1, 2, 3], [2, 4, 3], [3, 4, 5]])
        joints = RoadCapJoints([(vertices, faces)])
        meshes = MeshBuffers()
        outline = joints.draw(meshes, shapely.box(-1, -0.5, 1, 2), lambda xy: 0.3)
        self.assertTrue(outline.equals(shapely.box(-1, 0, 1, 2)))
        for x in (-1, 0):
            lane = joints.draw(meshes, shapely.box(x, -0.2, x + 1, 3), lambda xy: 0.4)
            self.assertTrue(lane.equals(shapely.box(x, 2, x + 1, 3)))
        points, triangles = map(np.asarray, meshes["road"])
        self.assertAlmostEqual(
            shapely.area(shapely.polygons(points[triangles, :2])).sum(), 6
        )
        edge = points[points[:, 1] == 0]
        self.assertEqual(set(edge[:, 0]), {-1, 0, 1})
        np.testing.assert_allclose(edge[:, 2], 0.2 * (1 - abs(edge[:, 0])))
        np.testing.assert_allclose(points[points[:, 1] == 2, 2], 0.3)

    def test_bridge_continues_sloping_pavement_above_a_depression(self):
        def road(xy):
            return 3 + 0.04 * xy[:, 0] - 0.02 * xy[:, 1]

        ground = MeshBuffers()
        for x in (0, 8):
            add_polygon_cap(ground, "road", shapely.box(x - 1, -1, x + 1, 1), road)
        ground.pack()
        joints = RoadCapJoints([ground["road"]])
        meshes = MeshBuffers()
        axis = shapely.LineString([(0, 0), (8, 0)])
        deck = shapely.box(0, -2, 8, 2)
        detached = shapely.box(12, -2, 15, 2)
        joints.draw(meshes, deck.union(detached), lambda xy: 0, profile=(0.17, [axis]))
        points = np.asarray(meshes["road"][0])
        main = points[:, 0] <= 8
        np.testing.assert_allclose(points[main, 2], road(points[main, :2]), atol=1e-6)
        np.testing.assert_array_equal(points[~main, 2], np.zeros((~main).sum()))

    def test_duplicate_cap_emits_no_second_surface(self):
        joints = RoadCapJoints([])
        meshes = MeshBuffers()
        deck = shapely.box(0, 0, 2, 2)
        joints.draw(meshes, deck, lambda xy: 1)
        self.assertTrue(joints.draw(meshes, deck, lambda xy: 2).is_empty)
        self.assertEqual(len(meshes["road"][1]), 2)


class LayeredRoadTests(unittest.TestCase):
    def test_tile_fragments_share_fork_pavement_regardless_of_source_order(self):
        lanes = [
            (2, [(0, 0), (5, 1)]),
            (2, [(0, 0), (9, 1.7)]),
            (3, [(0, 0), (9, -1.5)]),
        ]

        def draw(parts):
            caps = LayeredRoadCaps()
            for way, coords in parts:
                line = shapely.LineString(coords)
                caps.add(1, way, line, line.buffer(1, cap_style="flat"))
            mesh = MeshBuffers()
            rows = list(caps.draw(mesh, [], [], lambda xy: xy[:, 0] ** 2 * 0.001))
            self.assertEqual([way for way, _, _ in rows], [2, 3])
            first, second = (area for _, area, _ in rows)
            self.assertAlmostEqual(first.intersection(second).area, 0)
            expected = shapely.union_all(
                [shapely.LineString(c).buffer(1, cap_style="flat") for _, c in lanes]
            )
            self.assertAlmostEqual(
                expected.symmetric_difference(first.union(second)).area, 0
            )
            return np.asarray(mesh["road"][0])

        np.testing.assert_allclose(draw(lanes), draw(reversed(lanes)))

    def test_connected_end_preserves_separate_underpass_and_other_level(self):
        ground = MeshBuffers()
        for x in (0, 5):
            add_polygon_cap(
                ground, "road", shapely.box(x - 1, -2, x + 1, 2), lambda xy: 0
            )
        ground.pack()
        caps = LayeredRoadCaps()
        axis = shapely.LineString([(0, 0), (10, 0)])
        caps.add(1, 1, axis, shapely.box(0, -1, 10, 1))
        caps.add(2, 2, shapely.LineString([(3, -1), (3, 1)]), shapely.box(2, -1, 4, 1))
        meshes = MeshBuffers()
        approach = shapely.LineString([(-5, 0), (0, 0)])
        one, two = caps.draw(meshes, [ground["road"]], [approach], lambda xy: 5)
        self.assertTrue(one[1].equals(shapely.box(1, -1, 10, 1)))
        self.assertTrue(two[1].equals(shapely.box(2, -1, 4, 1)))
        points = np.asarray(meshes["road"][0])
        np.testing.assert_allclose(points[points[:, 0] == 1, 2], 0)
        np.testing.assert_allclose(points[points[:, 0] > 1, 2], 5)

    def test_crop_inside_shared_mouth_preserves_contact_only_there(self):
        ground = MeshBuffers()
        for x in (0, 5):
            add_polygon_cap(
                ground, "road", shapely.box(x - 1, -2, x + 1, 2), lambda xy: 0
            )
        ground.pack()
        caps = LayeredRoadCaps()
        axis = shapely.LineString([(-0.015, 0), (10, 0)])
        caps.add(
            1,
            1,
            axis,
            shapely.box(0, -1, 10, 1),
            extent=shapely.box(0, -10, 10, 10),
            width=2,
        )
        approach = shapely.LineString([(-5, 0), (-0.015, 0)])
        meshes = MeshBuffers()
        (cap,) = caps.draw(meshes, [ground["road"]], [approach], lambda xy: 5)
        self.assertTrue(cap[1].equals(shapely.box(1, -1, 10, 1)))
        points = np.asarray(meshes["road"][0])
        np.testing.assert_allclose(points[points[:, 0] == 1, 2], 0)

    def test_only_shared_bends_round_the_outer_corner(self):
        a = shapely.LineString([(0, 0), (5, 0)])
        b = shapely.LineString([(5, 0), (5, 5)])
        caps = LayeredRoadCaps([(1, 1, a), (1, 2, b)])
        pavement = caps.ribbon(a, 1, 2).union(caps.ribbon(b, 1, 2))
        self.assertTrue(pavement.covers(shapely.Point(5.5, -0.5)))
        self.assertEqual(pavement.bounds, (0, -1, 6, 5))
        separated = LayeredRoadCaps([(1, 1, a), (2, 2, b)])
        self.assertEqual(separated.ribbon(a, 1, 2).bounds, (0, -1, 5, 1))

    def test_soil_cut_closes_both_sides_of_a_sloping_road(self):
        meshes = MeshBuffers()
        road = shapely.box(0, 0, 4, 2)
        add_polygon_cap(meshes, "road", road, lambda xy: xy[:, 0] - 2)
        add_polygon_cap(meshes, "grass", shapely.box(-1, -1, 5, 3), lambda xy: 0)
        meshes.pack()
        v, f = meshes["road"]
        road_cut_walls(meshes, road, v[f], [meshes["grass"]])
        vertices, faces = map(np.asarray, meshes["retaining wall"])
        a, b, c = vertices[faces].transpose(1, 0, 2)
        area = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
        self.assertTrue((area > 0).all())
        self.assertAlmostEqual(area.sum(), 16)

    def test_rounded_cut_endpoint_keeps_its_soil_face(self):
        # Prague Main. GEOS can split off a second, sub-micron line at the tip.
        edge = np.array(
            [
                [-40.17067572863759, 111.22005078139019],
                [-31.74356469898316, 129.42801720107673],
            ]
        )
        soil = np.array(
            [
                [-29.228294144875846, 129.2216791087474, 0],
                [-30.366336, 130.632218, 0],
                [-31.979551, 129.221679, 0],
            ]
        )
        area = shapely.Polygon([*edge, [-44, 129]])
        road = np.c_[shapely.get_coordinates(area)[:3], np.ones(3)]
        meshes = MeshBuffers()
        road_cut_walls(meshes, area, road[None], [(soil, np.array([[0, 1, 2]]))])
        vertices, faces = map(np.asarray, meshes["retaining wall"])
        a, b, c = vertices[faces].transpose(1, 0, 2)
        areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
        self.assertTrue((areas > 1e-6).all())
        expected = area.boundary.intersection(shapely.Polygon(soil[:, :2])).length
        self.assertGreater(expected, 0.2)
        self.assertAlmostEqual(areas.sum(), expected)

    def test_steep_fork_keeps_ground_pins_and_mid_edge_contact(self):
        ground = MeshBuffers()
        add_polygon_cap(ground, "road", shapely.box(-2, -2, 1, 2), lambda xy: 0)
        ground.pack()
        layers = LayeredRoadCaps()
        stem = shapely.LineString([(0, 0), (5, 0)])
        layers.add(1, 1, stem, shapely.box(0, -2, 5, 2), grade=0.1)
        layers.add(
            1,
            2,
            shapely.LineString([(5, 1), (10, 1)]),
            shapely.box(5, 0, 10, 2),
            grade=0.1,
        )
        meshes = MeshBuffers()
        list(
            layers.draw(
                meshes,
                [ground["road"]],
                [shapely.LineString([(-5, 0), (0, 0)])],
                lambda xy: xy[:, 0] * 0.5,
            )
        )
        v, f = map(np.asarray, meshes["road"])
        self.assertEqual(len(layers.approaches), 2)
        np.testing.assert_allclose(v[v[:, 0] == 1, 2], 0)
        a, b, c = v[f].transpose(1, 0, 2)
        n = np.cross(b - a, c - a)
        self.assertLessEqual(
            (np.linalg.norm(n[:, :2], axis=1) / abs(n[:, 2])).max(),
            np.hypot(0.1, 0.08) + 1e-6,
        )
        self.assertLessEqual(abs(n[:, 0] / n[:, 2]).max(), 0.1 + 1e-6)
        self.assertLessEqual(abs(n[:, 1] / n[:, 2]).max(), 0.08 + 1e-6)
        middle = v[v[:, 0] == 5]
        z = {y: h for _, y, h in middle}
        self.assertAlmostEqual(z[0], (z[-2] + z[2]) / 2, places=6)

    def test_crossfall_follows_the_axis_and_preserves_the_inherited_edge(self):
        for inherited in (0.0, 0.105):
            ground = MeshBuffers()
            add_polygon_cap(
                ground,
                "road",
                shapely.box(-2, -5, 2, 0),
                lambda xy, slope=inherited: xy[:, 0] * slope,
            )
            ground.pack()
            caps = LayeredRoadCaps()
            axis = shapely.LineString([(0, 10), (0, 0)])
            caps.add(1, 1, axis, shapely.box(-2, -1, 2, 10), grade=0.10)
            meshes = MeshBuffers()
            list(
                caps.draw(
                    meshes,
                    [ground["road"]],
                    [shapely.LineString([(0, -5), (0, 0)])],
                    lambda xy: xy[:, 0] * 0.12,
                )
            )
            v = np.asarray(meshes["road"][0])
            for at, limit in ((0, inherited), (10, 0.08)):
                rim = v[v[:, 1] == at]
                self.assertEqual(len(np.unique(rim[:, 0])), 2)
                self.assertLessEqual(np.ptp(rim[:, 2]), 4 * limit + 1e-6)
                if not at:
                    np.testing.assert_allclose(rim[:, 2], rim[:, 0] * inherited)

    def test_approach_has_no_soil_stripe_at_the_paved_join(self):
        support = SupportProducts()
        edge = shapely.LineString([(-12, 0), (12, 0)])
        support.natural_pavement_edges = support.open_shoulder_edges = edge
        clear_paved_approaches(support, shapely.box(-3, 0, 3, 12))
        for remaining in (support.natural_pavement_edges, support.open_shoulder_edges):
            self.assertTrue(remaining.disjoint(shapely.box(-3, -1, 3, 1)))
            self.assertTrue(remaining.covers(shapely.Point(7, 0)))
