import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.facade import draw_facade
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import (
    WallGround,
    _footing_panels,
    footing_triangles,
    perimeter_minima,
)


class WallGroundTest(unittest.TestCase):
    def test_bulk_index_keeps_face_order_and_heights_across_vertical_panels(self):
        offsets = 2 * np.arange(600, dtype=np.float32)
        xyz = np.tile(np.array([[0, 0, 1], [1, 0, 2], [0, 1, 3]], np.float32), (600, 1, 1))
        xyz[:, :, 0] += offsets[:, None]
        xyz[1::2] = xyz[1::2, ::-1].copy()
        xyz[::10, :, 0] = offsets[::10, None]
        ground = WallGround.from_triangles(xyz)

        valid = np.arange(len(xyz)) % 10 != 0
        expected = shapely.polygons(xyz[valid, :, :2])
        np.testing.assert_array_equal(
            shapely.get_coordinates(ground.index.geometries), shapely.get_coordinates(expected)
        )
        probes = np.column_stack((offsets + .25, np.full(len(xyz), .25)))
        np.testing.assert_array_equal(ground.heights(probes), np.where(valid, 1.75, -np.inf))

    def test_indexed_footings_keep_local_vertices_and_quad_diagonals(self):
        quad = np.array([[0., 0., 1.], [2., 0., 2.], [2., 2., 4.], [0., 2., 8.]])
        second = quad + [2., 0., -6.]
        meshes = [
            (quad, np.array([[0, 1, 2, 3]], dtype=np.uint64)),
            (second, np.array([[0, 1, 3], [1, 2, 3]], dtype=np.int16)),
        ]
        xyz, faces = _footing_panels(meshes, 4)
        expected = np.vstack((quad[[[0, 1, 2], [0, 2, 3]]], second[meshes[1][1]]))
        self.assertEqual(faces.dtype, np.uint32)
        np.testing.assert_array_equal(xyz[faces], expected)

        for vertices, indices in (
            (second, np.array([[-4, 1, 3], [1, 2, 3]])),
            (np.vstack((second, quad)), meshes[1][1]),
        ):
            panels, faces = _footing_panels([meshes[0], (vertices, indices)], 4)
            self.assertIsNone(faces)
            np.testing.assert_array_equal(panels, expected)

    def test_footing_grid_keeps_spanning_faces_and_boundary_touches(self):
        a = np.array([[0., 0.], [0., 10.], [10., 10.], [10., 0.]])
        b = np.roll(a, -1, axis=0)
        triangles = np.array([
            [[-50, -30, 4], [60, 45, -5], [-20, 40, 5]],
            [[4, 4, -8], [6, 4, -8], [6, 6, -8]],
            [[10, 10, -7], [20, 10, 0], [20, 20, 0]],
        ], dtype=float)
        quad = np.array([[-5, -5, 0], [0, -5, 0], [0, 0, -9], [-5, 0, 0]], dtype=float)
        meshes = [
            (triangles.reshape(-1, 3), np.arange(9).reshape(-1, 3)),
            (quad, np.arange(4)[None]),
        ]
        selected, corners = footing_triangles(a, b, meshes)
        np.testing.assert_array_equal(selected, triangles[[0, 2]])
        self.assertEqual(len(corners), 2)
        minima = perimeter_minima(a, b, np.arange(4), np.full(4, 10.), np.vstack((selected, corners)))
        np.testing.assert_array_equal(minima, [-9., -7., -7., -9.])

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

    def test_buried_profiles_leave_daylight_between_separate_banks(self):
        terrain = np.array([
            [[1, 0, 1], [3, 0, 1], [1, 1, 1]],
            # This high vertex lies beyond the wall ribbon.
            [[3, 0, -1], [5, 0, -1], [4, 2, 4]],
            [[6, 0, 3], [8, 0, 3], [8, -1, 3]],
            # A point touching the ribbon has no horizontal span.
            [[5, .18, 4], [4, 1, 4], [6, 1, 4]],
            [[0, 0, -1], [10, 0, -1], [5, -1, -1]],
        ], dtype=float)
        ground = WallGround.from_triangles(terrain)
        a, b = np.array([0., 0.]), np.array([10., 0.])
        expected = shapely.MultiPolygon([shapely.box(1, 0, 3, 1.25), shapely.box(6, 0, 8, 2)])
        self.assertTrue(ground.buried(a, b, 0., 2., clearance=.25).equals(expected))
        reverse = shapely.MultiPolygon([shapely.box(7, 0, 9, 1.25), shapely.box(2, 0, 4, 2)])
        self.assertTrue(ground.buried(b, a, 0., 2., clearance=.25).equals(reverse))
        self.assertIsNone(ground.buried(a, b, 3.25, 5., clearance=.25))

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
