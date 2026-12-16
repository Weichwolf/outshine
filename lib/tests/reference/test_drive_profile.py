import unittest

import numpy as np
import shapely
from outshine.architecture.transport.drive_profile import fit_drive_profile
from outshine.architecture.transport.drive_sweep import fits_drive, steer
from outshine.geometry.triangle_projection import height_on_triangles


class DriveProfileTest(unittest.TestCase):
    axis = shapely.LineString(
        [(-12, -6), (5, -6), (6, -2), (6, 5), (-6, 5), (-6, -3), (0, -4), (0, -9)]
    )

    def test_full_width_clearance_and_triangle_gradient_in_both_directions(self):
        for axis in (self.axis, self.axis.reverse()):
            profile = fit_drive_profile(axis, width=3.4, rise=3.2)
            right, left = profile.sections.transpose(1, 0, 2)
            np.testing.assert_allclose(right[:, 2], left[:, 2])
            self.assertTrue((np.diff(right[:, 2]) >= 0).all())
            tri = np.stack(
                [
                    np.stack([right[:-1], right[1:], left[:-1]], 1),
                    np.stack([right[1:], left[1:], left[:-1]], 1),
                ],
                1,
            ).reshape(-1, 3, 3)
            delta = tri[:, 1:] - tri[:, :1]
            self.assertTrue((np.linalg.det(delta[:, :, :2]) > 0).all())
            slopes = np.linalg.solve(delta[:, :, :2], delta[:, :, 2:])
            self.assertAlmostEqual(
                np.linalg.norm(slopes, axis=1).max(), profile.peak_grade
            )
            faces = shapely.polygons(tri[:, :, :2])
            a, b = shapely.STRtree(faces).query(faces, "intersects")
            # The difference of the two planes is affine on each intersection.
            remote = b // 2 > a // 2 + 1
            a, b = a[remote], b[remote]
            points, owners = shapely.get_coordinates(
                shapely.intersection(faces[a], faces[b]), return_index=True
            )
            self.assertGreater(len(points), 0)
            lo = height_on_triangles(points[:, None], tri[a[owners]])
            hi = height_on_triangles(points[:, None], tri[b[owners]])
            np.testing.assert_allclose(hi - lo, 3.2)

    def test_allow_room_for_front_corner_swing_on_both_levels(self):
        for axis in (self.axis, self.axis.reverse()):
            path = steer(axis)
            self.assertIsNotNone(path)
            narrow = fit_drive_profile(axis, width=3.4, rise=3.2)
            wide = fit_drive_profile(axis, width=3.5, rise=3.2)
            self.assertFalse(fits_drive(path, narrow))
            self.assertTrue(fits_drive(path, wide))

    def test_reject_overlapping_tangent_arcs(self):
        self.assertIsNone(
            steer(shapely.LineString([(0, 0), (10, 0), (10, 4), (20, 4)]))
        )

    def test_wider_crossing_consumes_more_run(self):
        narrow = fit_drive_profile(self.axis, width=3, rise=3.2)
        wide = fit_drive_profile(self.axis, width=4, rise=3.2)
        self.assertGreater(wide.peak_grade, narrow.peak_grade)

    def test_no_crossing_or_folded_aisle(self):
        for coords in (
            [(0, 0), (10, 0)],
            [(0, 0), (10, 0), (0, 0)],
            [(0, 0), (3, 0), (3, 1), (0, 1)],
        ):
            self.assertIsNone(
                fit_drive_profile(shapely.LineString(coords), width=3.4, rise=3.2)
            )
