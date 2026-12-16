import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.facade_coverage import FacadeRepeat
from outshine.architecture.buildings.facade_layout import opening_axes
from outshine.architecture.buildings.tower_spandrels import local_panels
from outshine.world.regional_detail import visible_windows


class TowerSpandrels(unittest.TestCase):
    def test_same_exposed_beams_on_close_and_regional_towers(self):
        for rows in (12, 13, 14, 15, 41):
            for spacing in (2, 3):
                height = rows * 3.2
                repeat = FacadeRepeat(17, height, 5, rows, 0.68, 0.69)
                products = []
                _, glass, _ = visible_windows(
                    np.array([[-8.5, 100]]),
                    np.array([[8.5, 100]]),
                    np.array([0]),
                    np.array([height]),
                    np.array([True]),
                    900,
                    lambda use, spacing=spacing: np.array(
                        [[0.68], [0.69], [0], [spacing]]
                    ),
                    panels=products,
                )
                ((_, points, indices),) = products
                self.assertLessEqual(len(indices), 5 * np.ceil(rows / (spacing + 1)))
                self.assertTrue(np.all(points[:, 1] > glass[:, 1].max()))
                self.assertTrue(np.all(points[:, 1] < 100))
                regional = points[indices][:, :, 2]
                ((local, _),) = local_panels(repeat, spacing, np.ones(5), (), None, 0)
                near = local.reshape(-1, 4, 3)[:, :, 1]
                for floor in range(1, rows):
                    expected = 5 if (rows - floor) % (spacing + 1) else 0
                    for spans in (near, regional):
                        count = (
                            (spans.min(axis=1) < floor * 3.2)
                            & (spans.max(axis=1) > floor * 3.2)
                        ).sum()
                        self.assertEqual(count, expected)

    def test_skip_doors_hidden_bays_and_occluded_storeys(self):
        repeat = FacadeRepeat(13.6, 38.4, 4, 12, 0.52, 0.73)
        clear = shapely.box(0, 15, 13.6, 42)
        spans, levels = opening_axes(repeat)
        parts = list(local_panels(repeat, 2, np.array([2, 1, 0, 2]), (1,), clear, 3))
        self.assertEqual(len(parts), 1)
        points, faces = parts[0]
        self.assertGreaterEqual(points[:, 1].min() + 3, 15)
        self.assertTrue(
            ((points[:, 0] <= spans[0, 1]) | (points[:, 0] >= spans[-1, 0])).all()
        )
        self.assertLess(faces.max(), len(points))
        for sill, head in levels:
            self.assertFalse(((points[:, 1] > sill) & (points[:, 1] < head)).any())
