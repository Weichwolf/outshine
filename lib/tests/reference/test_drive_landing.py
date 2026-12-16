import unittest

import numpy as np
import shapely
from outshine.architecture.transport.drive_inlet import seat_inlet
from outshine.architecture.transport.drive_landing import fit_landing
from outshine.architecture.transport.drive_profile import fit_drive_profile


class DriveLandingTest(unittest.TestCase):
    def setUp(self):
        self.building = shapely.box(-10, -17, 10, 10).difference(
            shapely.box(-2, -2, 2, 2)
        )
        axis = shapely.LineString(
            [(-12, -6), (5, -6), (6, -2), (6, 5), (-6, 5), (-6, -3), (0, -4), (0, -9)]
        )
        self.profile = fit_drive_profile(axis, width=3.5, rise=3.2)
        self.exit = shapely.LineString([(0, -9), (0, -15)])

    def landing(self, exit_axis=None, clearance=2.8):
        return fit_landing(
            self.building,
            self.profile,
            self.exit if exit_axis is None else exit_axis,
            thickness=0.4,
            headroom=clearance,
        )

    def test_join_is_a_single_closed_slab_with_an_open_well(self):
        landing = self.landing()
        self.assertTrue(landing.deck.covers(self.exit.buffer(1.75)))
        self.assertFalse(landing.deck.covers(shapely.Point(0, 0)))
        self.assertEqual(landing.well.intersection(landing.deck).area, 0)
        edges = landing.triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
        self.assertEqual(len(np.unique(edges, axis=0)), len(edges))
        keys, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
        self.assertTrue((counts == 2).all())
        self.assertEqual(
            len(landing.vertices) - len(keys) + len(landing.triangles),
            2 - 2 * len(landing.deck.interiors),
        )
        triangles = landing.vertices[landing.triangles]
        ramp = triangles[
            landing.surface_faces - 2 * self.profile.upper_start : landing.surface_faces
        ]
        plan = shapely.area(shapely.polygons(ramp[:, :, :2])).sum()
        volume = np.linalg.det(triangles).sum() / 6
        self.assertAlmostEqual(volume, (landing.deck.area + plan) * 0.4)

    def test_keep_every_approach_break_and_skip_a_partial_first_contact(self):
        corners = np.array(
            [[-11.8, -8, 2], [-10, -8, 2], [-10, -4, 2], [-11.8, -4, 2.05]]
        )
        road = corners[[[0, 1, 2], [2, 3, 0]]]
        inlet = seat_inlet(self.profile, road, width=3.4)
        self.assertEqual(inlet.section, 1)
        self.assertEqual(len(inlet.seam), 3)
        landing = fit_landing(
            self.building,
            self.profile,
            self.exit,
            thickness=0.4,
            headroom=2.8,
            inlet=inlet,
        )
        for point in inlet.seam:
            self.assertTrue((landing.vertices == point).all(axis=1).any())
        self.assertAlmostEqual(
            landing.vertices[:, 2].max(), inlet.seam[:, 2].max() + inlet.lift[-1] + 3.2
        )
        for broken in [
            road[:1],
            np.vstack((road, road + [0, 0, 3])),
            road + np.array([[0, 0, 0], [0, 0, 0.1]])[:, None, :],
        ]:
            self.assertIsNone(seat_inlet(self.profile, broken, width=3.4))

    def test_approach_clears_a_raised_crossing_without_moving_the_inlet(self):
        corners = np.array([[-14, -10, 0], [-9, -10, 0], [-9, -3, 0], [-14, -3, 0]])
        road = corners[[[0, 1, 2], [2, 3, 0]]]
        crossing = road + [6, 0, 0.1]
        inlet = seat_inlet(self.profile, road, width=3.4, crossings=(crossing,))
        np.testing.assert_allclose(inlet.seam[:, 2], 0)
        self.assertAlmostEqual(inlet.lift[-1], 0.1)
        self.assertTrue((np.diff(inlet.lift) >= 0).all())
        landing = fit_landing(
            self.building,
            self.profile,
            self.exit,
            thickness=0.4,
            headroom=2.8,
            inlet=inlet,
        )
        self.assertAlmostEqual(landing.vertices[:, 2].max(), 3.3)

    def test_late_crossing_leaves_the_street_end_flush(self):
        corners = np.array([[-14, -10, 0], [-9, -10, 0], [-9, -3, 0], [-14, -3, 0]])
        road = corners[[[0, 1, 2], [2, 3, 0]]]
        crossing = road + [10, 0, 0.09]
        inlet = seat_inlet(self.profile, road, width=3.4, crossings=(crossing,))
        np.testing.assert_array_equal(inlet.lift[:2], 0)
        self.assertAlmostEqual(inlet.lift[-1], 0.09)
        self.assertTrue((np.diff(inlet.lift) >= 0).all())
        np.testing.assert_allclose(inlet.lift[::-1][:2], 0.09)

    def test_reject_low_headroom_and_missing_or_blocked_connections(self):
        self.assertIsNone(self.landing(clearance=2.81))
        for end in (
            [(0, -9), (0, -18)],
            [(1, -9), (0, -15)],
            [(0, -9), (5, -5), (5, 5)],
        ):
            self.assertIsNone(self.landing(shapely.LineString(end)))
