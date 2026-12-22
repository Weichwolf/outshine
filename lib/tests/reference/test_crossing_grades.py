"""Compare bounded crossing checks with complete triangle overlays."""

from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.crossing_grades import (
    _road_band_pairs,
    clip_grade_cells,
)
from outshine.architecture.transport.pavement_junction_fit import _overlap_peak


def strip():
    triangles = np.tile([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]], (320, 1, 1))
    triangles[:, :, 0] += 4 * np.arange(len(triangles))[:, None]
    return triangles


class CrossingGradesTest(TestCase):
    def test_peak_outside_first_candidates_keeps_exact_budget_and_skips_lower_faces(self):
        before = strip()
        # Identical inclined planes have large individual height ranges.
        before[:64, 1, 2] = 2.
        after = before.copy()
        after[:64, :, 2] += .0625
        after[170, 2, 2] = .125
        panels = shapely.polygons(before[:, :, :2])
        with patch.object(shapely, "intersection", wraps=shapely.intersection) as clip:
            peak = _overlap_peak(before, after, panels, panels, max_faces=320)
        self.assertEqual(peak, .125)
        self.assertLess(sum(len(call.args[0]) for call in clip.call_args_list), len(before))
        self.assertEqual(_overlap_peak(before, after, panels, panels, max_faces=319), np.inf)

    def test_high_point_contacts_do_not_set_the_peak_or_consume_the_face_budget(self):
        before = strip()
        after = before.copy()
        after[:64, :, 0] += 1
        after[:64, :, 2] = 3
        after[-1, :, 2] = .25
        panels = shapely.polygons(before[:, :, :2])
        grid = shapely.polygons(after[:, :, :2])
        self.assertEqual(_overlap_peak(before, after, panels, grid), .25)
        self.assertEqual(_overlap_peak(before, after, panels, grid, max_faces=256), .25)
        self.assertIsNone(_overlap_peak(before[:64], after[:64], panels[:64], grid[:64]))

    def test_station_bands_preserve_tips_partial_width_and_area_cutoff(self):
        xy = strip()[:, :, :2]
        xy[::5, 2, 1] = 2
        xy[1::5, 2, 1] = -1
        xy[2::5] = xy[2::5, ::-1]
        panels = shapely.polygons(xy)
        right = xy[:, :, 0].max(axis=1)
        width = np.resize([0., 1e-6, 2e-6, 3e-6, .25, 1.], len(right))
        bands = shapely.box(right - width, 0., right + .1, 1.)
        expected = clip_grade_cells(panels, bands)[:2]
        with patch.object(shapely, "intersection", wraps=shapely.intersection) as clip:
            actual = _road_band_pairs(panels, bands)
        np.testing.assert_array_equal(actual, expected)
        self.assertLess(len(clip.call_args.args[0]), len(panels))
