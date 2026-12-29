import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.transport.ground_crosswalks import GroundCrosswalk
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation.road_clearance import RoadClearance
from outshine.world.geometry_products import LocalGeometry
from outshine.world.scene import SceneView


class RoadVegetationClearanceTest(unittest.TestCase):
    def test_linked_walk_keeps_low_branches_out_and_the_canopy_above(self):
        local = LocalGeometry()
        course = shapely.LineString([(0, 0), (4, 0)])
        crossing = GroundCrosswalk(
            1, 2, course, course, 1.8, shapely.box(0, -0.9, 1, 0.9), course, None, ()
        )
        local.architecture.ground_crosswalks = (crossing,)
        self.assertFalse(list(local.linked_walk_surfaces()))
        local.architecture.ground_crosswalks = (
            replace(crossing, connected_course=course),
        )
        deck = np.array([[0, -1, 0], [4, -1, 0.3], [4, 1, 0.3], [0, 1, 0]])
        for offset in ([0, 0, 0], [0, 8, 0], [0, 0, 3]):
            local.geometry.add("sidewalk", deck + offset, [[0, 1, 2], [2, 3, 0]])
        local.support.ground_pavement_faces["sidewalk"] = (slice(0, 4),)
        view = SceneView.__new__(SceneView)
        view.local = local
        self.assertTrue(view.pedestrian_clearance.contains(shapely.Point(3, 0.3)))
        self.assertFalse(view.pedestrian_clearance.contains(shapely.Point(3, 0.6)))

        branch = MeshBuffers()
        branch.add("leaves", [[0, 0, 0], [0.1, -0.1, 0], [-0.1, 0.1, 0.1]], [[0, 1, 2]])
        poses = np.array([[2, 0, 1, 0, 1], [2, 0, 4, 0, 1], [2, 8, 1, 0, 1]])
        (kept,) = view.walk_headroom.prune([("tree", 0, branch, poses)])
        self.assertIs(kept[2], branch)
        np.testing.assert_array_equal(kept[3], poses[1:])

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
