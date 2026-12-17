"""Passage openings must preserve the walkable layer of surviving pavement."""

import unittest

import numpy as np
import shapely
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.terrain.support_products import DeckFaces, SupportProducts
from outshine.world.pavement_grade_surfaces import cut_access_surfaces


def opening(left, right):
    floor = np.array(
        [[left, -1, 0], [right, -1, 0], [right, 5, 0], [left, 5, 0]], float
    )
    return ClearanceCut(floor[[[0, 1, 2], [0, 2, 3]]], 2)


class AccessCuts(unittest.TestCase):
    def test_lower_openings_do_not_transfer_faces_to_the_gallery(self):
        floor = np.array([[0, 0, 1], [4, 0, 1], [0, 4, 1]], float)
        gallery = floor + [0, 0, 3]
        vertices = np.vstack((floor - [5, 0, 0], floor, gallery))
        meshes = {"paving": (vertices.tolist(), np.arange(9).reshape(-1, 3).tolist())}
        deck = DeckFaces(1, shapely.Polygon(gallery[:, :2]), {"paving": slice(2, 3)})
        support = SupportProducts(
            ground_pavement_faces={"paving": (slice(0, 2),)}, deck_faces=[deck]
        )
        cut_access_surfaces(
            meshes, ("paving",), (opening(-6, 1), opening(2, 3)), support, [], ()
        )
        vertices, faces = map(np.asarray, meshes["paving"])
        triangles = vertices[faces]
        np.testing.assert_array_equal(triangles[deck.faces["paving"]], gallery[None])
        (ground,) = support.ground_pavement_faces["paving"]
        self.assertTrue(np.all(triangles[ground, :, 2] == 1))
        remaining = shapely.union_all(shapely.polygons(triangles[ground, :, :2]))
        expected = (
            shapely.Polygon(floor[:, :2])
            .intersection(shapely.box(1, 0, 4, 4))
            .difference(shapely.box(2, 0, 3, 4))
        )
        self.assertLess(remaining.symmetric_difference(expected).area, 1e-7)
