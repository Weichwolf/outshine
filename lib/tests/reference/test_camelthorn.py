import unittest

import numpy as np
from outshine.materials.deadwood import BARK, HEARTWOOD
from outshine.vegetation.camelthorn import (
    ROOT_BURIAL_M,
    CamelthornStand,
    camelthorn_batches,
    regional_camelthorn,
    root_geometry,
    rooted_batches,
)
from outshine.vegetation.plants.vachellia.erioloba import dead_geometry, dead_plan
from shapely.geometry import LineString, box


def patch(x0, y0, x1, y1):
    xy = np.array(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    return np.column_stack((xy, xy[:, 0] / 4)), np.array(((0, 1, 2), (0, 2, 3)))


class CamelthornTest(unittest.TestCase):
    def test_short_stump_tapers_to_a_fork_and_roots_down_a_grade(self):
        soil = lambda xy: xy[:, 0] / 4
        pose = (0, 0, -ROOT_BURIAL_M, 1, 1)
        meshes = root_geometry(0, box(-5, -5, 5, 5), soil, pose)
        vertices, faces = (np.asarray(array) for array in meshes[BARK])
        relative = vertices[:, 2] - soil(vertices[:, :2])
        self.assertTrue(np.isfinite(vertices).all())
        self.assertGreater(np.ptp(vertices[relative < 0.10, 0]), 0.50)
        self.assertLess(relative.min(), 0)
        self.assertGreater(relative.max(), 2.0)
        self.assertTrue(len(faces) > 0)
        self.assertEqual(dead_plan(0).blades, ())
        self.assertEqual(set(dead_geometry(0)), {BARK, HEARTWOOD})

    def test_roots_skip_the_path_and_keep_the_solved_grade_at_distance(self):
        surface = {
            "ground": patch(-60, -60, 60, 60),
            "unpaved path": patch(-2, -60, 2, 60),
        }
        xy = np.array([[0, 20], [2.5, 20], [9, 45], [-24, 12], [65, 20]])
        marks = np.tile([0.33, 0.28, 0.42], (len(xy), 1))
        eye = np.zeros(2)
        route = LineString([(0, 0), (0, 7)])
        batches = list(
            rooted_batches(surface, box(-20, -58, 58, 58), xy, marks, eye, route)
        )
        self.assertEqual(len(batches), 1)
        _, group, _, poses = batches[0]
        self.assertIsNotNone(group)
        np.testing.assert_allclose(poses[0, :3], (9, 45, 9 / 4 - ROOT_BURIAL_M))

    def test_near_boundary_has_one_owner_and_regional_roots_use_the_tile_grade(self):
        radius = 10
        domain = box(-13, -8, 24, 8)
        xy = np.array([[9.9, 0], [10, 0], [15, 0], [20, 6], [20, -6]])
        stand = CamelthornStand(domain, xy, np.tile([0.33, 0.28, 0.42], (len(xy), 1)))
        near = list(
            camelthorn_batches(
                (stand,), {"ground": patch(-10, -10, 10, 10)}, np.array([50, 0]), radius
            )
        )
        points, _ = patch(10, -2, 22, 2)
        quad = np.array([[0, 1, 2, 3]])
        products = [
            ("sand", points, quad),
            ("unpaved path", *patch(14.6, -1, 15.5, 1)),
            ("regional water", *patch(10, 2, 22, 8)),
        ]
        west = list(
            regional_camelthorn((stand,), box(-12, -8, 10, 8), products, radius)
        )
        east = list(regional_camelthorn((stand,), box(10, -8, 22, 8), products, radius))
        self.assertEqual(west, [])
        self.assertEqual(len(near), 1)
        self.assertEqual(len(east), 1)
        self.assertEqual(near[0][1], east[0][0][1])
        np.testing.assert_allclose(
            near[0][3][:, :3], [[9.9, 0, 9.9 / 4 - ROOT_BURIAL_M]]
        )
        np.testing.assert_allclose(
            east[0][1][:, :3], [[10.0, 0, 10.0 / 4 - ROOT_BURIAL_M]]
        )
        np.testing.assert_allclose(near[0][3][:, 3:], east[0][1][:, 3:])
