import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.materials.detail_coordinates import VARIED_DETAILS
from outshine.materials.ground_detail import detail_scale, ground_detail
from outshine.materials.palette import (
    GROUND_BLENDS,
    SECONDARY_GROUND_BLENDS,
    SHOULDER_TARGET_BLEND,
)
from outshine.materials.salt_crust import SALT_CRUST, SALT_TREAD
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.mineral_surfaces import (
    MINERAL_SURFACES,
    SALT_WORN_SURFACES,
    mapped_minerals,
)
from outshine.terrain.salt_tracks import SaltWear, observed_salt_wear, salt_road_wear
from outshine.terrain.substrates.bedrock.igneous.granite import (
    GLACIATED_GRANITE_SURFACE,
)
from outshine.world.scene import SceneView


class MineralSurfaceTest(unittest.TestCase):
    def test_glaciated_granite_keeps_the_solved_surface_and_an_open_core(self):
        source = SimpleNamespace(
            lon=0., lat=0., metres=np.full(2, 1e5),
            metric=lambda lon, lat: np.column_stack((lon, lat)) * 1e5,
        )
        slab = shapely.box(0, 0, 0.00010, 0.00010)
        atlas = SimpleNamespace(mineral_surfaces=lambda extent: [("glaciated-granite", slab)])
        rock = mapped_minerals(atlas, source, 2229, 50)[GLACIATED_GRANITE_SURFACE]
        vertices = np.array([[-0.7, 4.0, 1.8], [0.65, 4.0, 2.1], [3.0, 7.0, 2.5]])
        faces = np.array([[0, 1, 2]])
        scene = SimpleNamespace(substrate_blends={})
        mixed = MINERAL_SURFACES["forest floor", GLACIATED_GRANITE_SURFACE]
        [(material, points, triangles)] = SceneView.blended_substrate(
            scene, "forest floor", vertices, faces, {mixed: rock},
        )
        np.testing.assert_array_equal(points, vertices)
        np.testing.assert_array_equal(triangles, faces)
        self.assertEqual(GROUND_BLENDS[material], GLACIATED_GRANITE_SURFACE)
        np.testing.assert_allclose(SceneView.ground_blend(scene, material, points), [0, .5, 1])
        np.testing.assert_array_equal(shapely.contains_xy(rock.interior, *vertices[:, :2].T), [0, 0, 1])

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

    def test_salt_road_wear_depends_on_tyre_corridors_and_preserves_explicit_finishes(self):
        traces = [
            (shapely.LineString([(-20, 0), (20, 0)]), {"class": "track", "surface": "ground"}),
            (shapely.LineString([(-20, 5), (20, 5)]), {"class": "track", "surface": "sand"}),
            (shapely.LineString([(0, -10), (0, 10)]), {"class": "track", "surface": "gravel"}),
        ]
        road = shapely.union_all([line.buffer(1.4, cap_style=2) for line, _ in traces])
        salt = shapely.box(-18, -10, 18, 10)
        tracks = salt_road_wear(traces, road, salt)
        source = SimpleNamespace(lon=0., lat=0., metres=np.full(2, 1e5))
        probes = np.array([[8., 0.79], [8., -0.79], [8., 0.], [8., 1.4], [0., 0.79], [8., 5.79]])
        depth, wear = tracks.fields(source, probes, 456)
        self.assertTrue((wear[:2] > 0.25).all())
        self.assertTrue(((depth[:2] > -0.029) & (depth[:2] < -0.009)).all())
        np.testing.assert_array_equal(wear[2:], 0)
        np.testing.assert_array_equal(depth[2:], 0)
        self.assertFalse(shapely.intersects_xy(tracks.footprint, 8., 5.))
        self.assertFalse(shapely.intersects_xy(tracks.footprint, 0., 0.))

    def test_photo_wear_respects_capture_date_water_and_existing_routes(self):
        source = SimpleNamespace(
            lon=0., lat=0., metres=np.full(2, 1e5),
            metric=lambda lon, lat: np.column_stack((lon, lat)) * 1e5,
            features=[
                ("transportation", shapely.LineString([(6, -5), (6, 5)]),
                 {"class": "track", "surface": "gravel"}),
            ],
        )
        observed = [{"date": "2009-10-27", "traces": [[[-.0006, 0.], [.0006, 0.]]]}]
        extent = shapely.box(-55, -15, 55, 15)
        salt = SimpleNamespace(interior=extent)
        water = (SimpleNamespace(footprint=shapely.box(-10, -2, -6, 2)),)
        self.assertIsNone(observed_salt_wear(source, observed, "2010-10-27", salt, extent, water))
        wear = observed_salt_wear(source, observed, "2009-10-27", salt, extent, water)
        probes = np.array([[-56., 0.], [-8., 0.], [6., 0.], [-32., 0.], [0., 0.]])
        depth, colour = wear.fields(source, probes, 456)
        np.testing.assert_array_equal(depth[:3], 0)
        np.testing.assert_array_equal(colour[:3], 0)
        self.assertLess(depth[3], -0.009)
        self.assertGreater(colour[3], 0.25)
        self.assertGreater(depth[4], depth[3])
        self.assertLess(colour[4], colour[3])

    def test_salt_wear_uses_secondary_surface_and_retains_undisturbed_vertices(self):
        vertices = np.array(((0., 0., 0.), (0., 1., 0.), (1., 1., 0.)))
        faces = np.array(((0, 1, 2),))
        source = SimpleNamespace(lon=0., lat=0., metres=np.full(2, 1e5))
        tracks = SaltWear(shapely.LineString([(-5, 0), (5, 0)]), shapely.box(-5, -1, 5, 1))
        scene = SimpleNamespace(substrate_blends={}, source=source, canopy_seed=456)
        exposure = SimpleNamespace(sample=lambda xy: np.ones(len(xy), dtype="f4"))
        mixed = MINERAL_SURFACES["ground", SALT_CRUST]
        [(material, points, triangles)] = SceneView.blended_substrate(
            scene, "ground", vertices, faces, {mixed: exposure}, salt_wear=tracks,
        )
        self.assertEqual(material, SALT_WORN_SURFACES[mixed])
        self.assertEqual(GROUND_BLENDS[material], SALT_CRUST)
        self.assertEqual(SECONDARY_GROUND_BLENDS[material], (SALT_TREAD, SHOULDER_TARGET_BLEND))
        np.testing.assert_array_equal(triangles, faces)
        np.testing.assert_array_equal(points[:, :2], vertices[:, :2])
        self.assertLess(points[0, 2], -.009)
        np.testing.assert_array_equal(points[1:, 2], 0)
        np.testing.assert_array_equal(vertices[:, 2], 0)
        blend = SceneView.ground_blend(scene, material, points)
        np.testing.assert_array_equal(blend[:, 0], 1)
        np.testing.assert_array_equal(blend[1:, 1], 0)


if __name__ == "__main__":
    unittest.main()
