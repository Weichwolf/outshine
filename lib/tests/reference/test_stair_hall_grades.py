import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_passages import BuildingPassage
from outshine.architecture.transport.stair_hall_grades import (
    grade_hall_floors,
    plan_hall_grades,
)
from outshine.architecture.transport.stairs import fit_counted_stairway


class StairHallGradesTest(unittest.TestCase):
    def setUp(self):
        first, second = (-1, 10), (1, 10)
        self.stairs = [
            fit_counted_stairway(
                shapely.LineString([(head[0], 0), head]), 1.4, (0, z), 10
            )
            for head, z in ((first, 1.4), (second, 1.8))
        ]
        main = shapely.LineString([first, (0, 12), (0, 26), (4, 26)])
        branch = shapely.LineString([second, (0, 12)])
        side = shapely.LineString([(-20, 21), (0, 21)])
        walk = {"class": "path", "subclass": "footway", "level": 0}
        self.hall = BuildingPassage(
            main,
            shapely.box(-4, 9, 4, 27),
            walk,
            0,
            5,
            vault=False,
            ground_branches=(main, branch, side),
        )
        self.source = [("transportation", side, walk)]

    def plan(self, blocked, *, reverse=False, outlet=2.0):
        stairs = list(reversed(self.stairs)) if reverse else self.stairs.copy()
        pair = self.stairs.copy()
        plans = plan_hall_grades(
            stairs,
            [(None, pair)],
            [self.hall],
            self.source,
            lambda xy: outlet - 0.04 * xy[:, 0],
            shapely.box(-25, -2, 10, 30),
            blocked,
        )
        self.assertTrue(all(any(a is b for a in pair) for b in stairs))
        return stairs, plans

    def test_flights_reach_one_turn_and_keep_the_side_exit_level(self):
        stairs, plans = self.plan(shapely.Polygon(), reverse=True)
        for stair in stairs:
            self.assertEqual(stair.ports[0].elevation, 0)
            self.assertAlmostEqual(stair.ports[1].elevation, 1.6)
        points = np.array(
            [
                [-1, 10, 1.4],
                [1, 10, 1.8],
                [0, 12, 1.72],
                [-0.4, 16, 2.1],
                [0.4, 16, 1.7],
                [0, 21, 2.3],
                [0, 26, 2],
                [-4, 21, 2.5],
                [8, 21, 3],
            ]
        )
        faces = np.array([[0, 1, 2], [3, 4, 5], [5, 6, 7], [6, 7, 8]])
        parts = [("sidewalk", points, faces), ("road", points, faces)]
        (_, fitted, _), (_, road, _) = grade_hall_floors(parts, plans, {}, {})
        np.testing.assert_allclose(fitted[:3, 2], 1.6)
        self.assertAlmostEqual(fitted[3, 2], fitted[4, 2])
        self.assertTrue(1.6 < fitted[3, 2] < 2)
        np.testing.assert_allclose(fitted[5:7, 2], 2)
        self.assertTrue(2 < fitted[7, 2] < 2.24)
        self.assertEqual(fitted[-1, 2], 3)
        self.assertIs(road, points)
        self.assertEqual(points[0, 2], 1.4)

    def test_failed_exit_or_obstructed_side_walk_cannot_move_the_stairs(self):
        for obstacle, level in (
            (shapely.box(-9, 20, -8, 21), 2),
            (shapely.Polygon(), 4),
        ):
            stairs, plans = self.plan(obstacle, outlet=level)
            self.assertFalse(plans)
            self.assertEqual(stairs, self.stairs)

    def test_both_sides_match_the_original_walk_before_the_next_bend(self):
        _, plans = self.plan(shapely.Polygon())
        _, side = plans[0]
        points = np.array(
            [
                [-station, 21 + offset, 2 + 0.04 * station + 0.02 * offset]
                for station in (side.stop, side.blend_end, side.blend_end + 0.5)
                for offset in (-0.5, 0.5)
            ]
        )
        faces = np.array([[0, 1, 2], [1, 3, 2], [2, 3, 4], [3, 5, 4]])
        parts = [("sidewalk", points, faces)]
        ((_, fitted, _),) = grade_hall_floors(parts, plans, {}, {})
        self.assertAlmostEqual(fitted[0, 2], fitted[1, 2])
        np.testing.assert_allclose(fitted[2:], points[2:])
        self.assertTrue(all(cut.is_simple for cut in side.breaks()))

    def test_a_short_side_arm_cannot_move_a_neighbouring_junction(self):
        layer, line, props = self.source[0]
        self.source = [(layer, shapely.LineString([(-4, 21), line.coords[-1]]), props)]
        stairs, plans = self.plan(shapely.Polygon())
        self.assertFalse(plans)
        self.assertEqual(stairs, self.stairs)
