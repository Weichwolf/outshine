import unittest

import numpy as np
import shapely
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import has_matching_surface


class SurfaceOverlayTest(unittest.TestCase):
    def test_matching_surface_with_a_nearly_collinear_edge(self):
        vertices = np.array(
            [
                [356.304271, 79.906547, 0],
                [353.80160472179375, 77.94294848435216, 0],
                [352.882897, 77.222128, 0],
                [352.882897, 79.1138698912832, 0],
            ]
        )
        faces = np.array([[0, 1, 2], [3, 1, 0]])
        surface = Mesh(vertices, faces)
        area = shapely.union_all(shapely.polygons(vertices[faces, :2]))
        self.assertTrue(has_matching_surface(surface, surface, area, 1e-3))
        partial = Mesh(vertices, faces[:1])
        self.assertFalse(has_matching_surface(partial, surface, area, 1e-3))
