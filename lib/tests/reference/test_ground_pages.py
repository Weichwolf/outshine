"""Travel shades only the ground under a requested lighting patch."""

import unittest
from types import SimpleNamespace

import numpy as np
from outshine.rendering.ground_pages import (
    HALF,
    PAGE_M,
    SLOTS,
    GroundIndex,
    GroundWindow,
)
from outshine.rendering.travel import _material, is_ground


def _surface(tx=0.):
    return SimpleNamespace(indices=object(), fixed_box=None, placements=np.array([(tx, 0., 0., 0., 1.)]))


class GroundIndexTest(unittest.TestCase):
    def test_pavement_edges_and_soil_shoulders_use_their_ground_layer(self):
        for parent, surfaces in (
            ("road", ("mineral pavement margin", "ochre pavement margin")),
            ("forest floor", ("forest roadside", "ochre roadside")),
        ):
            for name in surfaces:
                with self.subTest(name=name):
                    self.assertTrue(is_ground(name))
                    self.assertEqual(_material(name)[1], _material(parent)[1])

    def test_selects_crossing_faces_without_moving_vertices_or_reordering_materials(self):
        road, bank, verge = _surface(), _surface(1.), _surface()
        vertices = np.array([
            (14., -2., 0.), (14., 2., 0.), (15., 0., 0.),
            (3., -2., 0.), (3., 2., 0.), (12., 0., 0.),
        ])
        mesh = vertices, [(0, 1, 2), (3, 4, 5)]
        index = GroundIndex([road, bank, verge], {road.indices: mesh, verge.indices: mesh}, (10., 0., 2.), 12.)
        west = index.patch((-2., 0.), 1.)
        np.testing.assert_array_equal(west.indices, [(3, 4, 5), (3, 4, 5)])
        self.assertEqual(west.ranges, ((0, 0, 3), (1, 3, 0), (2, 3, 3)))
        east = index.patch((4., 0.), 1.)
        np.testing.assert_array_equal(east.indices, [(0, 1, 2), (0, 1, 2)])
        np.testing.assert_array_equal(west.indices, [(3, 4, 5), (3, 4, 5)])
        self.assertEqual(index.patch((0., 4.), 1.).ranges, ((1, 0, 0),))

    def test_deferred_attribute_replacement_keeps_the_original_mesh(self):
        road = _surface()
        floor = _surface()
        faces = [(0, 1, 2)]
        meshes = {
            road.indices: ([(8., 1.), (9., 1.), (8., 2.)], faces),
            floor.indices: ([(0., 0.), (1., 0.), (1., 1.)], faces),
        }
        fitted = SimpleNamespace(**vars(floor), attributes=("groundBlend",))
        index = GroundIndex([road, fitted], meshes, (0., 0., 1.), 4.)
        self.assertEqual(index.batches, [fitted])
        self.assertEqual(index.patch((0., 0.), 2.).ranges, ((0, 0, 3),))

    def test_retains_fitted_diagonal_and_shared_edges_at_page_seams(self):
        ground = _surface()
        mesh = [(0., 0., 1.), (1., 0., 0.), (1., 1., 2.), (0., 1., 0.)], [(0, 1, 2, 3)]
        index = GroundIndex([ground], {ground.indices: mesh}, (0., 0., 2.), 4.)
        for x in (-.5, .5, 1.5):
            page = index.patch((x, .5), 1.)
            np.testing.assert_array_equal(page.indices, [(0, 1, 2), (0, 2, 3)])
            self.assertEqual(page.indices.dtype, np.int32)
        self.assertEqual(index.patch((-1., 0.), 1.).ranges, ())

    def test_empty_and_outlying_surfaces_do_not_need_a_draw(self):
        road = _surface()
        road.fixed_box = np.array([[10., 12.], [-3., -1.], [1., 1.]])
        for batches in ([], [road]):
            index = GroundIndex(batches, {}, (0., 0., 2.), 16.)
            patch = index.patch((0., 0.), 16.)
            self.assertEqual(patch.ranges, ())
            self.assertEqual(patch.indices.shape, (0, 3))


class GroundWindowTest(unittest.TestCase):
    @staticmethod
    def _fill(window):
        for key in tuple(window.missing):
            window.store(key)

    def _check_resident(self, window):
        left, bottom, right, top = window.clip
        for j in range(bottom, top):
            for i in range(left, right):
                key = i, j
                self.assertEqual(window.slots.get(window.slot(key)), key)

    def test_out_and_back_reuses_both_sides_of_a_seam(self):
        window = GroundWindow()
        window.request((0., 0.))
        self.assertEqual(len(window.missing), (2 * HALF)**2)
        self._fill(window)
        centre = -HALF, -HALF, HALF, HALF
        self.assertEqual(window.clip, centre)

        for direction in (1, -1):
            window.request((PAGE_M * direction, 0.))
            self.assertEqual(len(window.missing), 2 * HALF)
            self._fill(window)
            self.assertEqual(window.clip, (direction - HALF, -HALF, direction + HALF, HALF))
            window.request((0., 0.))
            self.assertFalse(window.missing)
            self.assertEqual(window.clip, centre)

    def test_missing_outer_strip_keeps_the_completed_inner_strip_visible(self):
        window = GroundWindow()
        window.request((0., 0.))
        self._fill(window)
        # The camera crosses three page boundaries before the worker catches up.
        for step in (1, 2, 3):
            window.request((step * PAGE_M, 0.))
            for _ in range(5):
                window.store(window.missing[0])
        self._check_resident(window)
        left, bottom, right, top = window.clip
        self.assertLessEqual(left, 1)
        self.assertGreaterEqual(right, 5)
        self.assertLessEqual(bottom, -2)
        self.assertGreaterEqual(top, 2)

    def test_diagonal_travel_expands_valid_coverage_during_each_refill(self):
        window = GroundWindow()
        for x in range(-20, 20):
            window.request(((x + .3) * PAGE_M, (-x - .2) * PAGE_M))
            self._check_resident(window)
            for key in tuple(window.missing):
                left, bottom, right, top = window.clip
                window.store(key)
                window.request((x * PAGE_M, -x * PAGE_M))
                a, b, c, d = window.clip
                self.assertTrue(a <= left and b <= bottom and c >= right and d >= top)
                self._check_resident(window)
            self.assertLessEqual(len(window.slots), SLOTS**2)

    def test_jump_restores_the_centre_before_the_perimeter(self):
        window = GroundWindow()
        window.request((-PAGE_M, 0.))
        self._fill(window)
        window.request((0., PAGE_M))
        window.store(window.missing[0])
        window.request((SLOTS * PAGE_M, 0.))
        left, bottom, right, top = window.clip
        self.assertEqual((right - left) * (top - bottom), 0)
        for _ in range(4):
            window.store(window.missing[0])
        self.assertEqual(window.clip, (SLOTS - 1, -1, SLOTS + 1, 1))
        self._check_resident(window)
        self._fill(window)
        self.assertEqual(window.clip, (SLOTS - HALF, -HALF, SLOTS + HALF, HALF))
