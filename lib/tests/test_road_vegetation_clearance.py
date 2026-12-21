import unittest

import numpy as np
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation.road_clearance import RoadClearance


class RoadVegetationClearanceTest(unittest.TestCase):
    def test_sloped_deck_prunes_only_the_traffic_volume(self):
        deck = np.array([[0, -2, 2], [2, -2, 3], [2, 2, 3], [0, 2, 2]])
        pavement = (deck, [[0, 1, 2], [0, 2, 3]])
        woody = MeshBuffers()
        woody.probe_family = object()
        canopy = np.array([[-1, 0, 0], [3, 0, 0], [3, 0, 8], [-1, 0, 8]])
        woody.add("leaves", canopy, [[0, 1, 2, 3]])
        woody.surface_blends["leaves"] = 0.1 * (canopy[:, 0] + canopy[:, 2])
        placements = np.array(
            [[0, 0, 0, 0, 1], [0, 0, -9, 0, 1], [0, 0, 9, 0, 1], [12, 0, 0, 0, 1]]
        )
        (cut, kept) = RoadClearance((pavement,), 4).prune(
            [("tree", 1, woody, placements)]
        )
        self.assertIs(kept[2], woody)
        self.assertFalse(hasattr(cut[2], "probe_family"))
        np.testing.assert_array_equal(kept[3], placements[1:])
        vertices, faces = cut[2]["leaves"]
        a, b, c = vertices[faces].transpose(1, 0, 2)
        area = np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2
        self.assertAlmostEqual(area, 24)
        np.testing.assert_allclose(
            cut[2].surface_blends["leaves"], 0.1 * (vertices[:, 0] + vertices[:, 2])
        )

    def test_rotated_instance_keeps_geometry_on_the_far_side(self):
        pavement = (
            [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
            [[0, 1, 2], [0, 2, 3]],
        )
        woody = MeshBuffers()
        woody.add("leaves", [[0, 0, 1], [0, 1, 1], [1, 1, 1]], [[0, 1, 2]])
        placements = np.array([[2, 0, 0, np.pi / 2, 2], [-2.5, 0, 0, 0, 1]])
        cut, kept = RoadClearance((pavement,), 4).prune(
            [("tree", 0, woody, placements)]
        )
        self.assertIsNot(cut[2], woody)
        np.testing.assert_array_equal(cut[3], placements[:1])
        self.assertIs(kept[2], woody)
