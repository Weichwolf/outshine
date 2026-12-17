import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.world.passage_installation import install_passage_approach


def paving(area, z):
    points = shapely.get_coordinates(area)[:4]
    return Mesh(np.c_[points, np.full(4, z)], np.array([[0, 1, 2], [0, 2, 3]]))


class PassageInstallationTest(unittest.TestCase):
    def setUp(self):
        area = shapely.box(0, 0, 6, 2)
        self.plan = SimpleNamespace(
            footprint=area, floor=paving(area, 0), side_returns=(), links=()
        )
        lower = paving(shapely.box(-10, -10, 16, 12), -1)
        self.meshes = MeshBuffers()
        self.meshes.add("sidewalk", lower.vertices, lower.triangles)
        self.sections = {"sidewalk": [slice(0, 2)]}
        self.empty = shapely.Polygon()
        self.contacts = PlinthGradeContacts([], [], [], self.empty)

    def install(self):
        return install_passage_approach(
            self.plan, self.meshes, self.sections, self.contacts, self.empty, 0
        )

    def test_deck_preserves_the_original_surface_as_the_only_ground(self):
        self.assertTrue(self.install())
        v, f = map(np.asarray, self.meshes["sidewalk"])
        (part,) = self.sections["sidewalk"]
        np.testing.assert_allclose(v[f[part], 2], -1)
        self.assertTrue(part.start)
        np.testing.assert_allclose(v[f[: part.start], 2], 0)
        self.assertIn("bridge metal", self.meshes)
        self.assertIn("bridge deck", self.meshes)

    def test_overhead_paving_blocks_the_walk_without_partially_installing_it(self):
        upper = paving(shapely.box(1, -1, 2, 3), 1.7)
        self.meshes.add("sidewalk", upper.vertices, upper.triangles)
        original = tuple(map(np.asarray, self.meshes["sidewalk"]))
        self.assertFalse(self.install())
        self.assertEqual(set(self.meshes), {"sidewalk"})
        for old, new in zip(original, self.meshes["sidewalk"], strict=True):
            np.testing.assert_array_equal(new, old)
        self.assertEqual(self.sections, {"sidewalk": [slice(0, 2)]})

    def test_a_hall_does_not_remove_an_adjacent_foundation_or_water(self):
        host = shapely.box(0, 0, 8, 8)
        neighbour = shapely.box(6, 1, 10, 6)
        corridor = shapely.box(-1, 3, 10, 5)
        water = shapely.box(1, 2, 2, 7)
        forms = [
            SimpleNamespace(
                polygon=host,
                foundation=None,
                passages=[SimpleNamespace(corridor=corridor)],
            ),
            SimpleNamespace(polygon=neighbour, foundation=None, passages=[]),
        ]
        contacts = PlinthGradeContacts(forms, [host, neighbour], (), water)
        obstacles = contacts.passage_obstacles(corridor)
        self.assertTrue(obstacles.covers(water))
        self.assertTrue(obstacles.covers(neighbour))
        self.assertFalse(obstacles.intersects(shapely.Point(4, 4)))
