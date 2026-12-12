import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_lane_layout import PAINT_WIDTH_M
from outshine.architecture.transport.ground_lane_markings import ground_lane_markings
from outshine.architecture.transport.road_curves import fit_road_curves
from outshine.terrain.ground_surface import at_grade_routes


class RoadCurveTest(unittest.TestCase):
    def setUp(self):
        self.axis = shapely.LineString([(-30, 0), (0, 0), (30, 8)])
        self.tags = {"class": "secondary", "id": 1, "lanes": 2}
        self.road = ("transportation", self.axis, self.tags)

    def test_shared_curve_keeps_approaches_and_paint_inside_pavement(self):
        ((_, line, tags),) = fit_road_curves([self.road], 100)
        self.assertIs(tags, self.tags)
        self.assertGreater(len(line.coords), 3)
        self.assertEqual(line.coords[0], self.axis.coords[0])
        self.assertEqual(line.coords[-1], self.axis.coords[-1])
        directions = np.diff(line.coords, axis=0)
        bearings = np.arctan2(directions[:, 1], directions[:, 0])
        np.testing.assert_allclose(bearings[[0, -1]], [0, np.arctan2(8, 30)])
        self.assertLess(abs(np.diff(bearings)).max(), np.deg2rad(3))
        routes = [(line, tags)]
        surface = at_grade_routes(routes, shapely.box(-40, -40, 40, 40))["road"]
        paint = ground_lane_markings(routes, surface, shapely.Polygon(), {}, ())
        self.assertTrue(paint)
        self.assertTrue(surface.covers(shapely.union_all(paint)))
        self.assertTrue(
            line.buffer(PAINT_WIDTH_M / 2 + 1e-6).covers(shapely.union_all(paint))
        )

    def test_crossing_approach_and_built_contacts_are_unchanged(self):
        crossing = shapely.LineString([(2, -10), (2, 10)])
        for obstacle in [
            ("transportation", crossing, {"class": "rail"}),
            (
                "transportation",
                shapely.LineString([(-30, -5), (30, -5)]),
                {"class": "rail"},
            ),
            ("transportation", crossing, {"class": "path"}),
            ("building", shapely.box(0, 3, 3, 5), {}),
            ("waterway", crossing, {}),
        ]:
            with self.subTest(layer=obstacle[0]):
                self.assertIs(
                    fit_road_curves([self.road, obstacle], 100)[0][1], self.axis
                )

    def test_shared_branch_on_another_part_stays_connected(self):
        branch = shapely.LineString([(0, 0), (1, 15)])
        geometry = shapely.MultiLineString([self.axis, branch])
        road = ("transportation", geometry, self.tags)
        self.assertIs(fit_road_curves([road], 100)[0][1], geometry)
