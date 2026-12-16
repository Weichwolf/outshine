"""Display goods fit the plinth and remain closed across finish boundaries."""

import unittest
from collections import Counter

import numpy as np
from outshine.architecture.buildings.interiors.display_goods import pedestal_goods
from outshine.architecture.buildings.interiors.retail import CASE_DEPTH_M, MODULE_M


class DisplayGoodsTests(unittest.TestCase):
    def test_goods_rest_on_the_plinth_inside_its_edges(self):
        for use in ("sports", "shop", "gift"):
            for variant in range(4):
                with self.subTest(use=use, variant=variant):
                    parts = list(pedestal_goods(use, variant, 0.91))
                    x, height, depth = np.vstack([v for _, v, _ in parts]).T
                    self.assertAlmostEqual(height.min(), 0.91)
                    self.assertLess(np.abs(x).max(), MODULE_M / 2)
                    self.assertGreater(depth.min(), -CASE_DEPTH_M)
                    self.assertLess(depth.max(), 0)

    def test_turned_goods_have_closed_outward_surfaces(self):
        for use in ("sports", "gift"):
            for variant in range(4):
                surfaces = {}
                for _, points, faces in pedestal_goods(use, variant, 0):
                    surfaces.setdefault(id(points), (points, []))[1].append(faces)
                for vertices, sections in surfaces.values():
                    faces = np.vstack(sections)
                    edges = Counter(
                        (a, b)
                        for face in faces
                        for a, b in zip(face, np.roll(face, -1), strict=True)
                    )
                    self.assertTrue(
                        all(n == 1 and edges[b, a] == 1 for (a, b), n in edges.items())
                    )
                    a, b, c = vertices[faces].transpose(1, 0, 2)
                    normals = np.cross(b - a, c - a)
                    self.assertTrue(np.all(np.linalg.norm(normals, axis=1) > 0))
                    self.assertGreater(np.sum(a * normals), 0)
