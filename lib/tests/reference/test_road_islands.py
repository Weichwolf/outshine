import unittest
from types import SimpleNamespace

import numpy as np
from outshine.architecture.transport.road_islands import round_road_islands
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely import LineString, Point, Polygon, box


class RoadIslandTest(unittest.TestCase):
    def test_reserved_crossing_keeps_its_tip_while_free_corners_round(self):
        island = Polygon([(0, 0), (12, 0), (6, 12)])
        road = box(-5, -5, 17, 17).difference(island)
        crossing = box(5, 10, 7, 13)
        fitted = round_road_islands(road, [crossing])
        self.assertTrue(fitted.is_valid)
        self.assertTrue(fitted.exterior.equals(road.exterior))
        self.assertEqual(len(fitted.interiors), 1)
        self.assertLess(road.difference(fitted).area, 1e-9)
        gain = fitted.difference(road)
        self.assertTrue(gain.disjoint(crossing))
        self.assertTrue(gain.covers(Point(0.3, 0.1)))
        self.assertTrue(gain.covers(Point(11.7, 0.1)))

    def test_turn_on_grade_is_drivable_and_leaves_the_centre_unpaved(self):
        loop = LineString([(-10, -10), (10, -10), (10, 10), (-10, 10), (-10, -10)])
        source = SimpleNamespace(
            height=lambda xy: xy @ (0.02, 0.03),
            features=[("transportation", loop, {"class": "minor", "id": 1})],
        )
        meshes = assemble(source, 18)
        for x in np.linspace(7.15, 10, 15):
            self.assertTrue(meshes.support.road_footprint.covers(Point(x, x)))
            heights = support_height(meshes["road"], (x, x))
            self.assertTrue(len(heights))
            np.testing.assert_allclose(heights, 0.05 * x, atol=1e-5)
        self.assertFalse(len(support_height(meshes["road"], (6, 6))))
