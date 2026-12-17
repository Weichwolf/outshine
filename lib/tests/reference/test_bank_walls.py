"""Construction at solved still-water and channel edges."""

from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.architecture.transport.bank_walls import bank_wall_faces
from outshine.geometry.geodesy import metres_at
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.ground_detail import ground_detail
from outshine.materials.palette import SURFACES
from outshine.water.shore_grade import paved_revetments, shore_grade
from outshine.water.water_surface import WaterBody


class BankWallTests(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(lon=0., lat=0., metres=metres_at(0.), datum=0.)
        self.water = shapely.box(-40, -40, 0, 40)

    def draw(self, kind, rise, stations=(6., -6.), *, source=None):
        body = WaterBody(self.water, 0., water_class=kind)
        crest = np.column_stack((np.zeros(len(stations)), stations, np.full(len(stations), rise)))
        edges = np.stack((crest[:-1], crest[1:]), axis=1)
        meshes = MeshBuffers()
        bank_wall_faces(meshes, source or self.source, body, edges, np.zeros(edges.shape[:2]))
        meshes.pack()
        return meshes

    def test_wall_parts_follow_the_water_side_and_stay_below_the_walk(self):
        for kind, height, materials in (
            ("pond", 1.2, {"bank timber", "bank timber pile"}),
            ("pond", 2.5, {"bank sandstone", "bank sandstone ochre", "bank coping"}),
            ("lake", 3.5, {"bank sandstone", "bank sandstone ochre", "bank coping"}),
            ("reservoir", 4., {"bank concrete", "bank coping"}),
            ("canal", 2., {"bank steel", "bank coping"}),
            ("river", 3., {"bank steel", "bank coping"}),
            ("lake", 8., {"bank concrete", "bank coping"}),
        ):
            with self.subTest(kind=kind, height=height):
                meshes = self.draw(kind, height)
                self.assertEqual(set(meshes), materials)
                for name, (vertices, faces) in meshes.items():
                    self.assertIn(name, SURFACES)
                    self.assertGreaterEqual(vertices[:, 2].min(), -1e-9)
                    self.assertLessEqual(vertices[:, 2].max(), height + 1e-9)
                    self.assertLessEqual(vertices[:, 0].max(), 1e-9)
                    self.assertGreaterEqual(vertices[:, 0].min(), -0.201)
                    a, b, c = vertices[faces].transpose(1, 0, 2)
                    self.assertTrue((np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-10).all())

    def test_grain_follows_the_axis_of_each_timber(self):
        for material, along in (("bank timber", 1), ("bank timber pile", 0)):
            tint = ground_detail(material)[..., 0]
            self.assertLess(np.diff(tint, axis=along).std(), np.diff(tint, axis=1 - along).std())

    def test_earth_fixed_joints_survive_edge_splits_and_camera_motion(self):
        for kind in ("lake", "pond", "canal", "reservoir"):
            whole = self.draw(kind, 1.5)
            split = self.draw(kind, 1.5, (6., 1.23, -6.))
            source = SimpleNamespace(lon=0., lat=10 / self.source.metres[1], metres=self.source.metres)
            shifted = self.draw(kind, 1.5, (-4., -16.), source=source)
            for name, (points, _) in whole.items():
                with self.subTest(kind=kind, name=name):
                    def stations(vertices):
                        return np.unique(vertices[:, 1].round(5))

                    self.assertEqual(set(stations(split[name][0])) - {1.23}, set(stations(points)))
                    np.testing.assert_allclose(
                        stations(shifted[name][0] + [0., 10., 0.]), stations(points), atol=1e-5,
                    )

    def test_sustained_cliff_below_a_walk_stays_natural(self):
        body = WaterBody(self.water, 0., water_class="lake")
        walk = shapely.box(4, -50, 7, 50)
        shore = shore_grade((body,), shapely.box(-12, -15, 12, 15), walk)
        cliff = lambda xy: 1. + 1.5 * xy[:, 0]
        terrace = lambda xy: np.full(len(xy), 7.)
        self.assertIsNone(paved_revetments(shore, self.source, (), walk, cliff))
        self.assertIsNotNone(paved_revetments(shore, self.source, (), walk, terrace))
