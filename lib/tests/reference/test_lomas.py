import unittest
from types import SimpleNamespace

import numpy as np
from outshine.vegetation.lomas import (
    LOMAS_COMMUNITY,
    PATH_OVERHANG_M,
    LomasCover,
    herb_batches,
    root_lomas,
)


def level_strip(left, right):
    return (
        [[left, -3, 0], [right, -3, 0], [right, 3, 0], [left, 3, 0]],
        [[0, 1, 2], [0, 2, 3]],
    )


class LomasTest(unittest.TestCase):
    def test_local_community_and_season_are_required(self):
        source = SimpleNamespace(lon=-77.366, lat=-11.36, metres=np.full(2, 110000.0))
        atlas = SimpleNamespace(
            community_indices={}, community_windows=lambda bounds: [bounds]
        )
        cover = SimpleNamespace(source=source, atlas=atlas, month=2)
        self.assertIsNone(LomasCover.from_scene(cover))
        atlas.community_indices[LOMAS_COMMUNITY] = 1
        lomas = LomasCover.from_scene(cover)
        self.assertIsNotNone(lomas)
        self.assertEqual(
            list(lomas.batches({}, np.zeros(3), 2083, focal_pixels=700)), []
        )
        cover.month = 9
        self.assertGreater(lomas.growth, 0.9)

    def test_herbs_root_at_ground_and_leave_the_center_of_the_tread_clear(self):
        surfaces = {
            "grass": level_strip(-3.0, -0.9),
            "unpaved path": level_strip(-0.9, 0.9),
        }
        root = np.array([[-1.1, -0.1], [-1.19, 0.2], [0.0, 0.0]])
        marks = np.array([[0.4, 0.8, 0.0, 0.7]] * len(root))
        rooted = root_lomas(
            SimpleNamespace(exclusion=None), surfaces, np.zeros(2), root, marks
        )
        self.assertIsNotNone(rooted)
        xy, _, height, clearance = rooted
        np.testing.assert_array_equal(xy, root[:2])
        np.testing.assert_allclose(height, 0)
        np.testing.assert_allclose(
            clearance, [0.2 + PATH_OVERHANG_M, 0.29 + PATH_OVERHANG_M]
        )
        leaves = list(herb_batches(*rooted, 1.0, np.zeros(3), 700))
        self.assertTrue(leaves)
        self.assertLessEqual(
            max(points[:, 0].max() for _, points, _ in leaves), -0.9 + PATH_OVERHANG_M
        )
