import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.facade import FacadeView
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
