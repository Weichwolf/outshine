import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_caps import RoadCapJoints
from outshine.geometry.mesh_buffers import MeshBuffers


class RoadCapJointTests(unittest.TestCase):
    def test_overlapping_outline_and_lanes_continue_crowned_approach(self):
        vertices = np.array(
            [[x, y, 0.2 * (1 - abs(x))] for x in (-1, 0, 1) for y in (-1, 0)]
        )
        faces = np.array([[0, 2, 1], [1, 2, 3], [2, 4, 3], [3, 4, 5]])
        joints = RoadCapJoints([(vertices, faces)])
        meshes = MeshBuffers()
        outline = joints.draw(meshes, shapely.box(-1, -0.5, 1, 2), lambda xy: 0.3)
        self.assertTrue(outline.equals(shapely.box(-1, 0, 1, 2)))
        for x in (-1, 0):
            lane = joints.draw(meshes, shapely.box(x, -0.2, x + 1, 3), lambda xy: 0.4)
            self.assertTrue(lane.equals(shapely.box(x, 2, x + 1, 3)))
        points, triangles = map(np.asarray, meshes["road"])
        self.assertAlmostEqual(
            shapely.area(shapely.polygons(points[triangles, :2])).sum(), 6
        )
        edge = points[points[:, 1] == 0]
        self.assertEqual(set(edge[:, 0]), {-1, 0, 1})
        np.testing.assert_allclose(edge[:, 2], 0.2 * (1 - abs(edge[:, 0])))
        np.testing.assert_allclose(points[points[:, 1] == 2, 2], 0.3)

    def test_duplicate_cap_emits_no_second_surface(self):
        joints = RoadCapJoints([])
        meshes = MeshBuffers()
        deck = shapely.box(0, 0, 2, 2)
        joints.draw(meshes, deck, lambda xy: 1)
        self.assertTrue(joints.draw(meshes, deck, lambda xy: 2).is_empty)
        self.assertEqual(len(meshes["road"][1]), 2)
