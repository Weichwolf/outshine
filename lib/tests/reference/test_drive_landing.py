import unittest

import numpy as np
import shapely

from lib.experiments.transport.drive_landing import fit_landing
from lib.experiments.transport.drive_profile import fit_drive_profile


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

    def test_reject_low_headroom_and_missing_or_blocked_connections(self):
        self.assertIsNone(self.landing(clearance=2.81))
        for end in (
            [(0, -9), (0, -18)],
            [(1, -9), (0, -15)],
            [(0, -9), (5, -5), (5, 5)],
        ):
            self.assertIsNone(self.landing(shapely.LineString(end)))
