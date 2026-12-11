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

    def test_scope_clip_preserves_a_panel_beside_nearly_coincident_holes(self):
        panel = shapely.Polygon(
            [
                (209.335569, -220.57878),
                (208.665166, -221.249183),
                (209.335569, -221.925243),
            ]
        )
        scope = shapely.Polygon(
            [
                (0, 0),
                (2.750488370835614, 2.5489828798754317),
                (113.03721396933317, -116.45627157323814),
                (213.566462, -220.127617),
                (210.5344540907943, -223.13424758602997),
                (209.387687776716, -224.27141600842626),
                (107.66704133743329, -121.69223029991922),
            ],
            [
                [
                    (206.314603, -218.87878),
                    (206.27526108238192, -218.8391062044624),
                    (206.47147063453735, -219.0369718246508),
                ],
                [
                    (207.7333416207798, -220.309493384115),
                    (207.635569, -220.210895),
                    (207.42917045958646, -220.00275492621736),
                ],
                [
                    (209.47788544398264, -222.06876168543812),
                    (209.335569, -221.925243),
                    (208.83547131324374, -221.4209253849111),
                ],
            ],
        )
        rest = shapely.get_parts(
            shapely.constrained_delaunay_triangles(scope.difference(panel))
        )
        xy = np.concatenate(
            [np.asarray(triangle.exterior.coords)[:3] for triangle in (*rest, panel)]
        )
        vertices = np.c_[xy, 3 + 0.04 * xy[:, 0]]
        faces = np.arange(len(xy)).reshape(-1, 3)
        complete = Mesh(vertices, faces)
        missing = Mesh(vertices, faces[:-1])
        self.assertTrue(has_matching_surface(complete, complete, scope, 0.006))
        self.assertFalse(has_matching_surface(missing, complete, scope, 0.006))
