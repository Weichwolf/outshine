import unittest

import numpy as np
import shapely
from outshine.architecture.transport.road_deck_profiles import minimum_deck_lift
from outshine.contracts import Mesh


def _patch(left, right, height):
    xy = np.array([(left, 0), (right, 0), (right, 4), (left, 4)])
    return Mesh(np.c_[xy, np.full(4, height)], np.array([[0, 1, 2], [0, 2, 3]]))


class RoadDeckProfileTest(unittest.TestCase):
    def test_clearance_lift_is_limited_by_the_edge_of_the_lower_surface(self):
        top = _patch(0, 10, 5)
        floor = _patch(4, 6, 1)
        response = top.vertices[:, 0] / 10
        lift = minimum_deck_lift(
            top, response, shapely.box(0, 0, 10, 4), ((floor, 4.8),), 0.4
        )
        self.assertAlmostEqual(lift, 3.0)

    def test_lift_cannot_change_a_fixed_seat(self):
        top = _patch(0, 10, 5)
        floor = _patch(0, 2, 1)
        response = top.vertices[:, 0] / 10
        lift = minimum_deck_lift(
            top, response, shapely.box(0, 0, 10, 4), ((floor, 4.8),), 0.4
        )
        self.assertIsNone(lift)
