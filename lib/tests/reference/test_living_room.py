import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.balcony_bays import door_opening
from outshine.architecture.buildings.interiors import FINISHED_FLOOR_M
from outshine.architecture.buildings.interiors.living import _cushion
from outshine.architecture.buildings.interiors.window_views import draw_window_rooms
from outshine.geometry.mesh_buffers import MeshBuffers


def room(depth, *, entrance=False):
    meshes = MeshBuffers()
    slider = door_opening(2, 3.2)
    accepted = draw_window_rooms(
        meshes,
        [slider],
        np.zeros(2),
        np.array([1, 0]),
        np.array([0, -1]),
        4.0,
        3.2,
        shapely.box(0, 0, 4, depth),
        doorway=slider if entrance else None,
    )
    assert slider in accepted
    return np.asarray(meshes["interior joinery"][0]).reshape(-1, 8, 3)


class LivingRooms(unittest.TestCase):
    def test_rounded_padding_is_closed_and_bears_on_the_frame(self):
        for size in ((0.12, 0.37, 0.8), (0.664, 0.19, 0.60), (0.664, 0.69, 0.18)):
            points, faces = _cushion(*size)
            np.testing.assert_allclose(points.min(axis=0), 0, atol=1e-9)
            np.testing.assert_allclose(points.max(axis=0), size)
            a, b, c = points[faces].transpose(1, 0, 2)
            normals = np.cross(b - a, c - a)
            self.assertTrue(
                (np.einsum("ij,ij->i", normals, a - points.mean(axis=0)) > 0).all()
            )
            edges = np.stack((faces, np.roll(faces, -1, axis=1)), axis=-1).reshape(
                -1, 2
            )
            unique, counts = np.unique(
                np.sort(edges, axis=1), axis=0, return_counts=True
            )
            self.assertTrue((counts == 2).all())
            self.assertGreater(len(unique), 18)

    def test_shorten_the_suite_before_blocking_the_balcony(self):
        for depth, table in ((3.1, True), (2.4, False)):
            wood = room(depth)
            base = 4.0 + FINISHED_FLOOR_M
            self.assertAlmostEqual(wood[:, :, 2].min(), base)
            self.assertGreater(wood[:, :, 1].min(), 1.18)
            self.assertLess(wood[:, :, 1].max(), depth)
            self.assertGreater(wood[:, :, 0].min(), 0.70)
            self.assertLess(wood[:, :, 0].max(), 3.30)
            self.assertEqual(np.isclose(wood[:, :, 2], base + 0.40).any(), table)
            self.assertEqual(
                np.isclose(wood[:, :, 2], base + 2.06).any(axis=1).sum(), 3
            )

    def test_keep_entry_and_shallow_bay_free_of_lounge_furniture(self):
        for wood in (room(3.1, entrance=True), room(1.75)):
            self.assertEqual(len(wood), 1)
            self.assertLess(wood[:, :, 2].max(), 4.75)
