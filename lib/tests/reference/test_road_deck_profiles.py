import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.road_deck_profiles import minimum_deck_adjustment
from outshine.architecture.transport.road_deck_transition import _stacked_clearances
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    profile_grade,
    surface_index,
)
from outshine.contracts import Mesh


def _patch(left, right, height):
    xy = np.array([(left, 0), (right, 0), (right, 4), (left, 4)])
    return Mesh(np.c_[xy, np.full(4, height)], np.array([[0, 1, 2], [0, 2, 3]]))


class RoadDeckProfileTest(unittest.TestCase):
    def test_pavement_seam_keeps_exact_ends_and_distinct_interior_breaks(self):
        pavement = _patch(0, 4, 3)
        seam = shapely.LineString([(1, 1.5), (2.80000001, 1.5)])
        profile = pavement_edge_profile(pavement, surface_index(pavement), seam)
        np.testing.assert_allclose(
            np.asarray(profile.coords),
            [(1, 1.5, 3), (1.5, 1.5, 3), (2.80000001, 1.5, 3)],
            atol=1e-7,
            rtol=0,
        )

    def test_pavement_profile_uses_the_containing_face_at_close_breaks(self):
        stations = np.array([0, 0.4, 0.400001, 0.400003, 2])
        xy = np.column_stack((stations.repeat(2), np.tile([0.0, 2.0], 5)))
        faces = np.r_[
            np.arange(4)[:, None] * 2 + [0, 2, 1], np.arange(4)[:, None] * 2 + [1, 2, 3]
        ]
        pavement = Mesh(np.c_[xy, np.maximum(xy[:, 0] - 0.4, 0) * 0.08], faces)
        index = surface_index(pavement)
        seam = shapely.LineString([(0.1, 1), (1.9, 1)])
        for edge in (seam, seam.reverse()):
            profile = pavement_edge_profile(pavement, index, edge)
            self.assertIsNotNone(profile)
            self.assertAlmostEqual(profile_grade(profile), 0.08, delta=1e-7)

    def test_retained_crossing_is_lifted_over_only_when_its_vertical_order_is_known(
        self,
    ):
        footprint = shapely.box(0, 0, 10, 4)
        surface = _patch(0, 10, 7.0)
        crossing = SimpleNamespace(
            footprint=shapely.box(4, 0, 6, 4), top=_patch(4, 6, 1.5)
        )
        floors, ceilings = _stacked_clearances(surface, footprint, (crossing,), 4.8)
        lift = minimum_deck_adjustment(
            surface, np.ones(len(surface.vertices)), footprint, floors, ceilings, 1.0
        )
        self.assertAlmostEqual(lift, 0.3)
        for ambiguous in (_patch(4, 6, 7.0), _patch(4, 5, 1.5)):
            with self.subTest(vertices=ambiguous.vertices):
                crossing.top = ambiguous
                with self.assertRaisesRegex(ValueError, "no consistent vertical order"):
                    _stacked_clearances(surface, footprint, (crossing,), 4.8)

    def test_clearance_lift_is_limited_by_the_edge_of_the_lower_surface(self):
        top = _patch(0, 10, 5)
        floor = _patch(4, 6, 1)
        response = top.vertices[:, 0] / 10
        lift = minimum_deck_adjustment(
            top, response, shapely.box(0, 0, 10, 4), ((floor, 4.8),), (), 0.4
        )
        self.assertAlmostEqual(lift, 3.0)

    def test_lift_cannot_change_a_fixed_seat(self):
        top = _patch(0, 10, 5)
        floor = _patch(0, 2, 1)
        response = top.vertices[:, 0] / 10
        lift = minimum_deck_adjustment(
            top, response, shapely.box(0, 0, 10, 4), ((floor, 4.8),), (), 0.4
        )
        self.assertIsNone(lift)
