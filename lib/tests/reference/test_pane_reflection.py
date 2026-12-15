import unittest
from types import SimpleNamespace

import numpy as np
from outshine.rendering.glsl import projection
from outshine.rendering.pane_reflection import pane_candidate


class PaneReflectionTest(unittest.TestCase):
    def test_largest_visible_bank_shares_a_mirror(self):
        world = SimpleNamespace(
            look=np.array([0.0, 1.0, 0.0]), eye=np.array([10.0, 5.0, 3.0]), focal=720
        )
        camera, *_ = projection(world)

        def pane(x, y):
            return [(x, y, 2), (x + 2, y, 2), (x + 2, y, 4), (x, y, 4)]

        vertices = pane(7, 15) + pane(11, 15) + pane(9, 13) + pane(9, 4) + pane(50, 11)
        faces = np.arange(len(vertices)).reshape(-1, 4)
        area, plane = pane_candidate(vertices, faces, world.eye, camera)
        self.assertAlmostEqual(area, 2 * 144**2 / (1280 * 720))
        np.testing.assert_allclose(plane.mirror() @ [10, 5, 3, 1], [10, 25, 3, 1])
        np.testing.assert_allclose(plane.mirror() @ [9, 15, 3, 1], [9, 15, 3, 1])
        self.assertEqual(
            pane_candidate(vertices, faces[:, ::-1], world.eye, camera), (0, None)
        )

    def test_rooflights_and_empty_batches_need_no_vertical_mirror(self):
        eye = np.array([0.0, 0.0, 1.0])
        self.assertEqual(pane_candidate([], [], eye, np.eye(4)), (0, None))
        self.assertEqual(
            pane_candidate(
                [[0, 0, 0], [0.5, 0, 0], [0, 0.5, 0]], [[0, 1, 2]], eye, np.eye(4)
            ),
            (0, None),
        )
