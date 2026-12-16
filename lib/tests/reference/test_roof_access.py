import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.roof_access import service_rows
from outshine.architecture.buildings.roof_edges import draw_flat_roof
from outshine.architecture.buildings.roof_services import draw_roof_services
from outshine.geometry.mesh_buffers import MeshBuffers


class RoofAccess(unittest.TestCase):
    roof = shapely.affinity.rotate(shapely.box(-11, -7, 11, 7), 32)

    def roof_mesh(self, latitude, eye=20, **tags):
        mesh = MeshBuffers()
        draw_flat_roof(
            mesh,
            self.roof,
            12,
            {"building": "apartments", "render_height": 12, "solar": "yes", **tags},
            view=FacadeView((6, -10), 720, eye),
            source=SimpleNamespace(lat=latitude),
        )
        mesh.pack()
        return mesh

    def test_stair_head_stays_on_skyline_when_crossing_roof_level(self):
        for latitude in (35, -35):
            aerial = self.roof_mesh(latitude)
            street = self.roof_mesh(latitude, eye=1.7)
            for material in ("wall", "painted iron", "roof terrace", "roof membrane"):
                np.testing.assert_array_equal(aerial[material][0], street[material][0])
            roof = shapely.MultiPoint(aerial["roof membrane"][0][:, :2]).convex_hull
            landing = shapely.MultiPoint(aerial["roof terrace"][0][:, :2]).convex_hull
            self.assertGreater(roof.centroid.y * latitude, 0)
            self.assertGreater(landing.area, 2)
            access = roof.union(landing)
            self.assertTrue(self.roof.buffer(-0.88).covers(access))
            panels = aerial["solar glass"][0].reshape(-1, 8, 3)
            self.assertTrue(
                shapely.disjoint(access, shapely.polygons(panels[:, :4, :2])).all()
            )

    def test_keep_hatch_on_low_or_mechanical_roofs(self):
        for tags in ({"render_height": 3}, {"air_conditioning": "yes"}):
            mesh = self.roof_mesh(35, **tags)
            self.assertIn("painted iron", mesh)
            self.assertIn("solar glass", mesh)
            self.assertNotIn("roof membrane", mesh)

    def test_door_does_not_flip_when_camera_origin_moves(self):
        bed = shapely.Polygon(
            [
                (5.668615, 13.056334),
                (9.537999, 17.259688),
                (12.450630, 15.041771),
                (14.553323, 13.270068),
                (11.290865, 8.577489),
            ]
        )

        def door(x, y):
            mesh = MeshBuffers()
            draw_roof_services(
                mesh,
                shapely.affinity.translate(bed, x, y),
                0,
                {"render_height": 8},
                False,
                latitude=37,
            )
            return np.asarray(mesh["painted iron"][0]) - [x, y, 0]

        np.testing.assert_allclose(door(0, 0), door(34.12, -47.3), atol=1e-7)

    def test_hatch_and_plant_only_serve_reachable_wings(self):
        bed = shapely.union_all([shapely.box(0, 0, 15, 10), shapely.box(18, 0, 28, 10)])
        deck = bed.buffer(0.65, join_style="mitre")
        for span in (0, 0.5, 1.5):
            with self.subTest(span=span):
                walkable = deck
                if span:
                    walkable = deck.union(
                        shapely.box(14, 5 - span / 2, 19, 5 + span / 2)
                    )
                mesh = MeshBuffers()
                draw_roof_services(
                    mesh,
                    bed,
                    12,
                    {"solar": "yes", "air_conditioning": "yes"},
                    True,
                    walkable=walkable,
                )
                hatch = np.asarray(mesh["painted iron"][0])
                self.assertLess(hatch[:, 0].max(), 15)
                for material in ("solar glass", "roof coping"):
                    points = np.asarray(mesh[material][0])
                    self.assertLess(points[:, 0].min(), 15)
                    self.assertEqual(points[:, 0].max() > 18, span == 1.5)
                    self.assertTrue(
                        shapely.contains_xy(walkable, *points[:, :2].T).all()
                    )

    def test_service_walk_rejects_isolated_or_narrow_connections(self):
        roof = shapely.box(-4, -4, 4, 4).union(shapely.box(6, -4, 12, 4))
        for gap, expected in ((0, False), (0.4, False), (0.85, True)):
            deck = roof if not gap else roof.union(shapely.box(3, -gap / 2, 7, gap / 2))
            mask, pads = service_rows(
                deck, np.zeros(2), np.eye(2), np.array([[9, 0]]), 1.78, 1.1, 0.75
            )
            self.assertEqual(mask.tolist(), [expected])
            self.assertEqual(len(pads), 2 if expected else 0)

    def test_each_side_has_a_work_position_and_shared_rows_use_one_pad(self):
        deck = shapely.box(-4, -3, 10, 6)
        sites = np.array([[6, 0], [6, 2.95]])
        served, pads = service_rows(
            deck, np.zeros(2), np.eye(2), sites, 1.78, 1.1, 0.75
        )
        self.assertTrue(served.all())
        np.testing.assert_allclose(pads[:, 1], [-1.475, 1.475, 4.425])
        cut = deck.difference(shapely.box(5, -3, 7, -1.2))
        served, pads = service_rows(cut, np.zeros(2), np.eye(2), sites, 1.78, 1.1, 0.75)
        self.assertEqual(served.tolist(), [False, True])
        self.assertEqual(len(pads), 2)
