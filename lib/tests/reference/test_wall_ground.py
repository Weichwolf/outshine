import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.facade import draw_facade
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround, perimeter_minima


class WallGroundTest(unittest.TestCase):
    def test_perimeters_include_courtyards_and_tangent_contacts(self):
        # A steep notch under an inner wall, plus a separate sloping bank.
        terrain = np.array(
            [
                [[4.9, 3.9, 5], [5.0, 4.1, -2], [5.1, 3.9, 5]],
                [[13, 1, 3], [12, 3, 1], [12, -1, 2]],
                [[14, 1, -20], [14, 1, -10], [16, 1, -20]],
            ],
            dtype=float,
        )
        footprints = np.array(
            [
                shapely.Polygon(
                    shapely.box(0, 0, 10, 10).exterior,
                    [shapely.box(4, 4, 6, 6).exterior],
                ),
                shapely.box(11, 0, 12, 1),
                shapely.box(12.5, 2, 13.5, 4),
                shapely.box(13.5, 0, 16, 1),
                shapely.box(12.5 + 1e-15, 2, 13.5, 4),
            ]
        )
        rings, parents = shapely.get_rings(footprints, return_index=True)
        points, owners = shapely.get_coordinates(rings, return_index=True)
        edges = np.flatnonzero(owners[1:] == owners[:-1])
        low = np.full(len(footprints), 8.0)
        actual = perimeter_minima(
            points[edges], points[edges + 1], parents[owners[edges]], low, terrain
        )
        ground = WallGround.from_triangles(terrain)
        expected = np.minimum(low, [ground.minimum(p.boundary) for p in footprints])
        np.testing.assert_allclose(actual, expected, atol=1e-12)
        self.assertLess(actual[0], low[0])
        self.assertLess(actual[2], low[2])
        self.assertEqual(actual[4], low[4])

    def test_floor_reuses_coplanar_ground_without_overlapping_its_triangles(self):
        ground = WallGround.from_triangles(
            np.array([[[0, 0, 0], [1, 0, 0.08], [1, 1, 0.08]]])
        )
        floor = shapely.box(0, 0, 1, 1)
        open_floor = ground.open_floor(floor, np.zeros(2), 0.0, np.array([0.08, 0.0]))
        self.assertAlmostEqual(open_floor.area, 0.5)
        self.assertTrue(open_floor.equals(shapely.Polygon([(0, 0), (1, 1), (0, 1)])))

    def test_narrow_hill_contact_removes_the_whole_window_but_keeps_its_wall(self):
        a, b = np.array([0, 0]), np.array([12, 0])
        surfaces = {
            "sidewalk": (
                [[4.45, -0.17, 0], [4.55, -0.17, 0], [4.50, -0.14, 2.4]],
                [[0, 1, 2]],
            ),
        }
        buried = WallGround(surfaces).buried(a, b, 0, 6.4)
        self.assertTrue(buried.covers(shapely.Point(4.5, 2.3)))
        self.assertFalse(buried.intersects(shapely.box(4, 3.3, 5, 6.0)))

        mesh = MeshBuffers()
        draw_facade(
            mesh,
            a,
            b,
            0,
            6.4,
            FacadeView((4.5, -6)),
            grounded=False,
            bays=True,
            buried=buried,
        )
        glass = np.asarray(mesh["glass"][0])
        chosen_bay = glass[(glass[:, 0] > 3.8) & (glass[:, 0] < 5.2)]
        self.assertGreater(len(chosen_bay), 0)
        self.assertGreater(chosen_bay[:, 2].min(), 3.2)
        self.assertTrue(np.any((glass[:, 0] < 3) & (glass[:, 2] < 3.2)))
        points, faces = mesh["wall"]
        triangles = np.asarray(points)[faces]
        wall = shapely.union_all(
            shapely.polygons(
                triangles[np.all(triangles[:, :, 1] == 0, axis=1)][:, :, [0, 2]]
            )
        )
        self.assertTrue(wall.covers(shapely.Point(4.5, 1.4)))
