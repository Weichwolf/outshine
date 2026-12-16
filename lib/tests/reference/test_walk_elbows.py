import unittest
from fractions import Fraction
from itertools import product

import numpy as np
import shapely
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.walk_elbows import fit_walk_elbow

from lib.tests.fixtures.infrastructure.grade_certificates import elbow_peak_lower_um


class WalkElbowTests(unittest.TestCase):
    def test_optimal_contacts_and_two_frame_gradients(self):
        for angle, level, rise in product((20, -55, 90), (False, True), (-1.5, 0.25)):
            with self.subTest(angle=angle, level=level, rise=rise):
                bearings = np.deg2rad([35, 35 + angle])
                axes = np.column_stack([np.cos(bearings), np.sin(bearings)])
                origin = np.array([45.0, -80.0])
                ends = origin + axes * [[4], [5]]
                points = np.vstack([ends[0], origin, ends[1]])
                levels = [Fraction(rise), Fraction(0)]
                fit = fit_walk_elbow(points, levels, 1, 0.08, 0.02, level_ends=level)
                v, f = fit.floor.vertices, fit.floor.triangles
                panels = shapely.polygons(v[f, :2])
                self.assertTrue(shapely.is_ccw(shapely.get_exterior_ring(panels)).all())
                slopes = _face_gradients(v[:, :2], f, v[:, 2])
                strips = []
                for i, axis in enumerate(axes):
                    strip = shapely.LineString([origin, ends[i]]).buffer(
                        0.5, cap_style="flat"
                    )
                    strips.append(strip)
                    hit = shapely.area(shapely.intersection(panels, strip)) > 1e-10
                    self.assertLessEqual(max(abs(slopes[hit] @ axis)), 0.08 + 1e-10)
                    self.assertLessEqual(
                        max(abs(slopes[hit] @ (axis[::-1] * [-1, 1]))), 0.02 + 1e-10
                    )
                    edge = v[np.isclose((v[:, :2] - ends[i]) @ axis, 0, atol=1e-9)]
                    self.assertEqual(len(edge), 2)
                    self.assertAlmostEqual(edge[:, 2].mean(), fit.contacts[i])
                    if level:
                        self.assertAlmostEqual(np.ptp(edge[:, 2]), 0)
                area = shapely.union_all(strips)
                self.assertAlmostEqual(shapely.area(panels).sum(), area.area)
                self.assertLess(
                    area.symmetric_difference(shapely.union_all(panels)).area, 1e-10
                )
                if rise == 0.25:
                    np.testing.assert_array_equal(fit.contacts, [rise, 0])
                else:
                    q = fit.inner_corner + (origin - fit.inner_corner) * 1e-7
                    bound = elbow_peak_lower_um(
                        points, levels, q, 1, 0.08, 0.02, level_ends=level
                    )
                    peak = (fit.contacts[0] - rise) * 1e6
                    self.assertAlmostEqual(fit.contacts.sum(), rise)
                    self.assertGreater(bound, 0)
                    self.assertLessEqual(bound, peak)
                    self.assertLess(peak - bound, 2)

    def test_no_grade_and_domain_limits(self):
        points = [(2, 0), (0, 0), (0, 1)]
        fit = fit_walk_elbow(points, [1, 2], 1, 0, 0, level_ends=True)
        np.testing.assert_array_equal(fit.floor.vertices[:, 2], 1.5)
        for end in [(0, 0), (1, 0), (-1, 1), (0, 0.45)]:
            self.assertIsNone(
                fit_walk_elbow(
                    [*points[:2], end], [1, 2], 1, 0.08, 0.02, level_ends=True
                )
            )
        for q in [(0.51, 0.5), (-0.1, 0.1)]:
            with self.assertRaises(ValueError):
                elbow_peak_lower_um(points, [1, 2], q, 1, 0.08, 0.02, level_ends=True)
