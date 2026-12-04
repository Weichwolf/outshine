import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.crossing_profiles import (
    ProfileCrossing,
    fit_crossing_profiles,
)
from outshine.architecture.transport.rail_profiles import ballast_profile
from outshine.geometry.surface_overlay import face_height, surface_overlay


def profile(axis, width, grade, change, *, pin_all=False):
    station, sections, _, _ = route_sections(shapely.LineString(axis), width)
    pins = (
        range(len(station)) if pin_all else (0, 1, len(station) - 2, len(station) - 1)
    )
    return ballast_profile(
        station,
        sections,
        np.zeros(len(station)),
        np.full(len(station), -np.inf),
        fixed_stations=[(i, 0.0) for i in pins],
        maximum_grade=grade,
        maximum_grade_change=change,
    )


class CrossingProfilesTest(unittest.TestCase):
    def test_routes_fit_together_over_the_full_crossing(self):
        rail = profile([(-50, 0), (50, 0)], 4.0, 0.03, 0.002)
        road = profile([(-18, -46), (18, 46)], 6.0, 0.08, 0.006)
        contact = ProfileCrossing(1, 0, shapely.box(-8, -8, 8, 8), 3.2)
        fixed_rail = profile([(-50, 0), (50, 0)], 4.0, 0.03, 0.002, pin_all=True)
        fixed_road = profile([(-18, -46), (18, 46)], 6.0, 0.08, 0.006, pin_all=True)
        self.assertEqual(fit_crossing_profiles((fixed_rail, road), (contact,)), ())
        self.assertEqual(fit_crossing_profiles((rail, fixed_road), (contact,)), ())
        rail_mesh, road_mesh = fit_crossing_profiles((rail, road), (contact,))
        xy, above, below = surface_overlay(road_mesh, rail_mesh, contact.area)
        clearance = face_height(road_mesh, above, xy) - face_height(
            rail_mesh, below, xy
        )
        self.assertGreaterEqual(clearance.min(), contact.clearance_m - 1e-7)
        self.assertLess(rail_mesh.vertices[:, 2].min(), 0)
        self.assertGreater(road_mesh.vertices[:, 2].max(), 0)
        for mesh, layout, maximum in ((rail_mesh, rail, 0.03), (road_mesh, road, 0.08)):
            height = mesh.vertices[::2, 2]
            np.testing.assert_allclose(height[[0, 1, -2, -1]], 0)
            self.assertLessEqual(
                abs(np.diff(height) / np.diff(layout.station)).max(), maximum + 1e-8
            )

    def test_rejects_a_clearance_impossible_at_fixed_grades(self):
        rail = profile([(-50, 0), (50, 0)], 4.0, 0.03, 0.002, pin_all=True)
        road = profile([(0, -30), (0, 30)], 6.0, 0.08, 0.006, pin_all=True)
        crossing = ProfileCrossing(1, 0, shapely.box(-8, -8, 8, 8), 4.7)
        self.assertEqual(fit_crossing_profiles((rail, road), (crossing,)), ())
