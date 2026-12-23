import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering import pane_reflection
from outshine.rendering.glsl import projection
from outshine.rendering.pane_reflection import BLOCK_SIZE, PaneBank, pane_candidate


class PaneReflectionTest(unittest.TestCase):
    def test_area_bound_keeps_joint_mirrors_and_prunes_distant_orientations(self):
        eye = np.array([0., 0., 2.])
        world = SimpleNamespace(look=np.array([0., 1., 0.]), eye=eye, focal=720.)
        pane = np.array([[-1., 10., 1.], [0., 10., 1.], [0., 10., 2.], [-1., 10., 2.]])
        vertices = np.vstack((pane, pane + [1.5, 0., 0.], pane[:, [1, 0, 2]] + [500., 0., 0.]))
        faces = np.arange(len(vertices)).reshape(-1, 4)
        reduced = pane_reflection.PaneIndex.prepare(vertices, faces).significant(eye, world.focal)
        self.assertEqual(reduced.shape, (4, 3))
        for offset in (0., 3.):
            world.eye = eye + [0., offset, 0.]
            camera, *_ = projection(world)
            expected, plane = pane_candidate(vertices, faces, world.eye, camera)
            actual, mirror = pane_candidate(vertices, reduced, world.eye, camera)
            self.assertGreater(expected, pane_reflection.MIN_SCREEN_FRACTION)
            self.assertEqual(actual, expected)
            np.testing.assert_array_equal(mirror.mirror(), plane.mirror())

    def test_pane_can_become_significant_at_the_travel_limit(self):
        eye = np.array([0., 0., 1.])
        world = SimpleNamespace(look=np.array([0., 1., 0.]), eye=eye, focal=720.)
        y = pane_reflection.PANE_TRAVEL_M + 4.
        vertices = np.array([[-.5, y, .5], [.5, y, .5], [.5, y, 1.5], [-.5, y, 1.5]])
        faces = np.array([[0, 1, 2, 3]])
        reduced = pane_reflection.PaneIndex.prepare(vertices, faces).significant(eye, world.focal)
        score, _ = pane_candidate(vertices, faces, eye, projection(world)[0])
        self.assertLess(score, pane_reflection.MIN_SCREEN_FRACTION)
        world.eye = eye + [0., pane_reflection.PANE_TRAVEL_M, 0.]
        score, _ = pane_candidate(vertices, reduced, world.eye, projection(world)[0])
        self.assertGreater(score, pane_reflection.MIN_SCREEN_FRACTION)

    def test_index_reselects_opposite_facades_across_travel_windows(self):
        pane = np.array([[-1., 0., 0.], [1., 0., 0.], [1., 0., 2.], [-1., 0., 2.]])
        vertices = np.vstack((pane, pane[::-1] + [0., 400., 0.], pane[:, [0, 2, 1]], pane * 0))
        quads = np.arange(len(vertices)).reshape(-1, 4)
        for faces in (quads, quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)):
            index = pane_reflection.PaneIndex.prepare(vertices, faces)
            with patch.object(np, "unique", side_effect=AssertionError("regrouped static panes")):
                for y, start in ((-5., 0), (405., 4), (-5., 0)):
                    selected = index.significant(np.array([0., y, 1.]), 720.)
                    np.testing.assert_array_equal(selected, start + np.array([[0, 1, 2], [0, 2, 3]]))
        horizontal = pane_reflection.PaneIndex.prepare(vertices, quads[2:])
        self.assertEqual(horizontal.significant(np.zeros(3), 720.).shape, (0, 3))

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

    def test_travel_across_glazing_rechecks_facing_and_culls_hidden_blocks(self):
        # The partial block includes a back face at the starting pose.
        # On the return leg the origin's facing information applies again.
        origin = np.array([0., 0., 2.])
        world = SimpleNamespace(eye=origin, focal=720., look=np.array([0., 1., 0.]))
        front = np.array([[-1., 4., 1.], [1., 4., 1.], [1., 4., 3.], [-1., 4., 3.]])
        hidden = np.tile(front + [100., 0., 0.], (2 * BLOCK_SIZE, 1))
        vertices = np.vstack((hidden, front, front[::-1]))
        quads = np.arange(len(vertices)).reshape(-1, 4)
        for faces in (quads, quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)):
            bank = PaneBank.prepare(vertices, faces, origin)
            for y, heading in ((8., -1.), (8., 1.), (0., 1.)):
                world.eye = np.array([0., y, 2.])
                world.look = np.array([0., heading, 0.])
                camera, *_ = projection(world)
                expected, plane = pane_candidate(vertices, faces, world.eye, camera)
                with patch.object(pane_reflection, "_visible", wraps=pane_reflection._visible) as visible:
                    score, mirror = bank.candidate(world.eye, camera)
                self.assertEqual(score, expected)
                if plane is None:
                    self.assertIsNone(mirror)
                    visible.assert_not_called()
                else:
                    np.testing.assert_array_equal(mirror.mirror(), plane.mirror())
                    self.assertLessEqual(len(visible.call_args.args[0]), 4)

    def test_plane_groups_keep_lexicographic_tie_order(self):
        vertices = np.array([[0., 1., 0.], [1., 1., 0.], [1., 1., 1.]])
        triangles = np.stack([vertices * scale for scale in (4., 1., 2., 4., 1.)])
        _, _, _, groups = pane_reflection._facing(triangles, np.zeros(3))
        np.testing.assert_array_equal(groups, [2, 0, 1, 2, 0])

    def test_rooflights_and_empty_batches_need_no_vertical_mirror(self):
        eye = np.array([0.0, 0.0, 1.0])
        self.assertEqual(pane_candidate([], [], eye, np.eye(4)), (0, None))
        self.assertEqual(
            pane_candidate(
                [[0, 0, 0], [0.5, 0, 0], [0, 0.5, 0]], [[0, 1, 2]], eye, np.eye(4)
            ),
            (0, None),
        )
