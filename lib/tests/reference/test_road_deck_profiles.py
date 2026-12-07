import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.road_deck_profiles import minimum_deck_lift
from outshine.architecture.transport.road_deck_transition import _stacked_floors
from outshine.contracts import Mesh


def _patch(left, right, height):
    xy = np.array([(left, 0), (right, 0), (right, 4), (left, 4)])
    return Mesh(np.c_[xy, np.full(4, height)], np.array([[0, 1, 2], [0, 2, 3]]))


class RoadDeckProfileTest(unittest.TestCase):
    def test_retained_crossing_is_lifted_over_only_when_its_vertical_order_is_known(
        self,
    ):
        footprint = shapely.box(0, 0, 10, 4)
        surface = _patch(0, 10, 7.0)
        crossing = SimpleNamespace(
            footprint=shapely.box(4, 0, 6, 4), top=_patch(4, 6, 1.5)
        )
        floors = _stacked_floors(surface, footprint, (crossing,), 4.8)
        lift = minimum_deck_lift(
            surface, np.ones(len(surface.vertices)), footprint, floors, 1.0
        )
        self.assertAlmostEqual(lift, 0.3)
        for ambiguous in (_patch(4, 6, 7.0), _patch(4, 5, 1.5)):
            with self.subTest(vertices=ambiguous.vertices):
                crossing.top = ambiguous
                with self.assertRaisesRegex(ValueError, "not wholly below"):
                    _stacked_floors(surface, footprint, (crossing,), 4.8)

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
