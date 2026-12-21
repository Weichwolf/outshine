import unittest
from types import SimpleNamespace

import numpy as np
from outshine.rendering.glsl import projection
from outshine.rendering.pane_reflection import PaneBank, pane_candidate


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

    def test_turn_uses_first_visible_member_of_a_nearly_coplanar_bank(self):
        world = SimpleNamespace(eye=np.array([0., 0., 2.]), focal=720.)

        def pane(x, y):
            return [(x, y, 1), (x + 2, y, 1), (x + 2, y, 3), (x, y, 3)]

        # Both panes round to the same distance key, but each heading
        # should reflect about the plane of the window it actually sees.
        vertices = pane(-21, 10.01) + pane(19, 10.)
        faces = np.arange(len(vertices)).reshape(-1, 4)
        bank = PaneBank.prepare(vertices, faces, world.eye)
        for x in (2., -2., 0., 2.):
            world.look = np.array([x, 1., 0.]) / np.hypot(x, 1.)
            camera, *_ = projection(world)
            area, plane = bank.candidate(world.eye, camera)
            expected, mirror = pane_candidate(vertices, faces, world.eye, camera)
            self.assertEqual(area, expected)
            if not x:
                self.assertIsNone(plane)
            else:
                np.testing.assert_array_equal(plane.mirror(), mirror.mirror())
                self.assertEqual(plane.offset, 10.01 if x < 0 else 10.)

    def test_rooflights_and_empty_batches_need_no_vertical_mirror(self):
        eye = np.array([0.0, 0.0, 1.0])
        self.assertEqual(pane_candidate([], [], eye, np.eye(4)), (0, None))
        self.assertEqual(
            pane_candidate(
                [[0, 0, 0], [0.5, 0, 0], [0, 0.5, 0]], [[0, 1, 2]], eye, np.eye(4)
            ),
            (0, None),
        )
