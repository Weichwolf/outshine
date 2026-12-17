import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.passage_decks import passage_deck
from outshine.contracts import Mesh
from outshine.terrain.wall_ground import WallGround


def patch(west, east, left, right):
    return Mesh(
        np.array(
            [[west, 0, left], [east, 0, right], [east, 2, right], [west, 2, left]]
        ),
        np.array([[0, 1, 2], [0, 2, 3]]),
    )


def deck(ground):
    plan = SimpleNamespace(
        floor=patch(0, 6, 0, 0),
        footprint=shapely.box(0, 0, 6, 2),
        side_returns=(),
    )
    return passage_deck(plan, ground, thickness_m=0.1, clearance_m=0.2)


class PassageDeckTest(unittest.TestCase):
    def test_sloping_bank_retains_only_the_lower_drainage_surface_under_the_span(self):
        result = deck(patch(-1, 7, -0.7, 0.1))
        np.testing.assert_allclose(result.opening.bounds, (0, 0, 3, 2), atol=1e-6)
        soffit = result.soffit
        panels = soffit.vertices[soffit.triangles]
        np.testing.assert_allclose(panels[:, :, 2], -0.1)
        normals = np.cross(panels[:, 1] - panels[:, 0], panels[:, 2] - panels[:, 0])
        self.assertTrue((normals[:, 2] < 0).all())
        surface = result.drainage_floor
        ground = WallGround.from_triangles(surface.vertices[surface.triangles])
        np.testing.assert_allclose(
            ground.heights(np.array([[1, 1], [5, 1], [6.5, 1]])), [-0.5, 0, 0.05]
        )

    def test_sealed_depression_and_narrow_crack_are_not_outlets(self):
        bowl = Mesh(
            np.vstack((patch(0, 6, 0, 0).vertices, [3, 1, -1])),
            np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]]),
        )
        self.assertIsNone(deck(bowl))
        self.assertIsNone(deck(patch(0, 6, -0.301, 0)))

    def test_upper_support_wins_when_pavement_overlaps_soil(self):
        low = patch(-1, 7, -1, -1)
        high = patch(2, 4, 0, 0)
        result = deck(
            Mesh(
                np.vstack((low.vertices, high.vertices)),
                np.vstack((low.triangles, high.triangles + 4)),
            )
        )
        self.assertTrue(result.opening.disjoint(shapely.box(2.01, 0, 3.99, 2)))
        self.assertEqual(len(shapely.get_parts(result.opening)), 2)
