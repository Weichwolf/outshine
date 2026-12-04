import unittest
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.materials.detail_coordinates import VARIED_DETAILS
from outshine.materials.ground_detail import detail_scale, ground_detail
from outshine.materials.palette import GROUND_BLENDS
from outshine.materials.salt_crust import SALT_CRUST
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.mineral_surfaces import MINERAL_SURFACES, mapped_minerals
from outshine.world.scene import SceneView


class MineralSurfaceTest(unittest.TestCase):
    def test_mineral_exposure_feathers_the_pan_edge_and_keeps_a_rocky_island(self):
        pan = shapely.box(0, 0, .002, .002).difference(shapely.box(.0004, .0007, .0008, .0012))
        source = SimpleNamespace(
            lon=0., lat=0., metres=np.full(2, 1e5),
            metric=lambda lon, lat: np.column_stack((lon, lat)) * 1e5,
        )
        atlas = SimpleNamespace(mineral_surfaces=lambda extent: [("salt-crust", pan)])
        mineral = mapped_minerals(atlas, source, 2229, 200)[SALT_CRUST]
        probes = np.array([[-2, 120], [4, 120], [7, 120], [40, 140], [60, 90], [100, 100]])
        weights = mineral.sample(probes)
        np.testing.assert_allclose(weights, (0, 0.1982507, 0.5, 1, 0, 1), atol=1e-6)
        unoptimized = PolygonExposure(mineral.footprint, mineral.footprint.boundary, 14)
        np.testing.assert_array_equal(weights, unoptimized.sample(probes))

    def test_salt_detail_resolves_measured_ridges_and_varies_the_repeat(self):
        detail = ground_detail(SALT_CRUST)
        span, _, height_span = detail_scale(SALT_CRUST)
        height = (detail[..., 2] - 0.5) * height_span
        self.assertIn(SALT_CRUST, VARIED_DETAILS)
        self.assertGreater(span / 16, 0.20)
        self.assertLess(span / 16, 0.33)
        self.assertGreater(height.max(), 0.012)
        self.assertLess(height.max(), 0.022)
        self.assertEqual(np.count_nonzero(detail[..., 2] == 1), 0)
        self.assertGreater(np.std(detail[..., 3]), 0.02)

    def test_exposure_weights_reach_the_material_draw(self):
        vertices = np.array(((0., 0., 0.), (1., 0., 0.), (0., 1., 0.)))
        faces = np.array(((0, 1, 2),))

        class Scene:
            substrate_blends = {}

        scene = Scene()
        exposure = SimpleNamespace(sample=lambda xy: np.array([0., 0.5, 1.], dtype="f4"))
        mixed = MINERAL_SURFACES["ground", SALT_CRUST]
        [(material, points, triangles)] = SceneView.blended_substrate(
            scene, "ground", vertices, faces, {mixed: exposure},
        )
        self.assertEqual(GROUND_BLENDS[material], SALT_CRUST)
        np.testing.assert_array_equal(points, vertices)
        np.testing.assert_array_equal(triangles, faces)
        np.testing.assert_array_equal(SceneView.ground_blend(scene, material, points), (0, 0.5, 1))


if __name__ == "__main__":
    unittest.main()
