import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.plants.grewia import flavescens
from outshine.vegetation.plants.heteropogon import contortus
from outshine.vegetation.rocky_grassland import (
    PROFILE,
    RockyGrassland,
    summer_rain_straw,
)
from outshine.vegetation.rocky_scrub import RockyScrub


class RockyGrasslandTest(unittest.TestCase):
    def setUp(self):
        origin = np.array([25.0, -21.0])
        metres = np.array([104000.0, 111000.0])
        source = SimpleNamespace(
            receipts=(),
            lon=origin[0],
            lat=origin[1],
            metres=metres,
            metric=lambda lon, lat: (np.column_stack((lon, lat)) - origin) * metres,
        )
        extent = shapely.box(-40.0, -40.0, 40.0, 40.0)
        outline = shapely.transform(extent, lambda xy: xy / metres + origin)
        self.cover = SimpleNamespace(
            source=source,
            exclusion=None,
            coordinates=lambda xy: (xy / metres + origin).T,
            atlas=SimpleNamespace(
                rocky_grasslands=lambda window: ((PROFILE, outline),),
                native_mask=lambda lat, lon, taxon: np.full(
                    len(lat), taxon in (contortus.TAXON_ID, flavescens.TAXON_ID)
                ),
            ),
        )
        self.rock = shapely.box(-4.0, -4.0, 4.0, 4.0)
        self.route = shapely.LineString([(-30.0, 12.0), (30.0, 12.0)])
        self.sward = RockyGrassland.from_scene(
            self.cover,
            datetime(2008, 5, 30),
            333,
            [("transportation", self.route, {"class": "track"})],
            self.rock,
        )

    def test_cover_respects_rock_route_and_edge_at_both_scales(self):
        xy = np.array([[0.0, 0.0], [0.0, 12.0], [45.0, 0.0], [15.0, 15.0], [38.0, 0.0]])
        density, dry = self.sward.fields(xy)
        np.testing.assert_equal(density[:3], 0)
        self.assertGreater(density[3], 0)
        self.assertGreater(dry[3], 0.75)
        self.assertLess(density[4], density[3])
        close = self.sward.landscape(np.array([0.0, 0.0, 1.65]))
        distant = self.sward.landscape(np.array([-140.0, 0.0, 1.65]))
        self.assertEqual(close.transform, distant.transform)
        self.assertGreater(distant.pixels[..., 3].sum(), 3 * close.pixels[..., 3].sum())
        for position in xy[:3]:
            x, y = (
                np.floor(
                    (position - np.asarray(close.transform[:2]))
                    * close.transform[2:]
                    * np.array(close.pixels.shape[1::-1])
                )
                .astype(int)
                .clip(0, np.array(close.pixels.shape[1::-1]) - 1)
            )
            self.assertEqual(distant.pixels[y, x, 3], 0)

    def test_native_culms_fit_on_solved_ground_and_clear_the_rock(self):
        xy = np.array([[-15.0, 0.0], [0.0, 0.0], [0.0, 12.0]])
        marks = np.array([[0.007, 0.10, 0.0], [0.007, 0.10, 0.0], [0.007, 0.10, 0.0]])
        base = np.array(
            [
                [-40.0, -40.0, 2.0],
                [40.0, -40.0, 2.0],
                [40.0, 40.0, 2.0],
                [-40.0, 40.0, 2.0],
            ]
        )
        surfaces = {"ground": (base, np.array([[0, 1, 2], [0, 2, 3]]))}
        with patch(
            "outshine.vegetation.rocky_grassland.tile_sites", return_value=[(xy, marks)]
        ):
            meshes = {
                name: (points, triangles)
                for name, points, triangles in self.sward.batches(
                    surfaces, np.array([-14.0, 0.0, 3.65])
                )
            }
        self.assertEqual(set(meshes), {contortus.STRAW, contortus.AWNS})
        points, _ = meshes[contortus.STRAW]
        self.assertLess(points[:, 2].min(), 2.0)
        self.assertGreater(points[:, 2].max(), 2.2)
        self.assertFalse(shapely.intersects_xy(self.rock, *points[:, :2].T).any())
        self.assertTrue((points[:, 0] < -14.5).all())

    def test_summer_rain_curing_swaps_with_hemisphere(self):
        warm = datetime(2008, 1, 25)
        cold = datetime(2008, 7, 25)
        self.assertLess(summer_rain_straw(warm, -21), 0.35)
        self.assertGreater(summer_rain_straw(cold, -21), 0.85)
        self.assertGreater(summer_rain_straw(warm, 21), 0.85)
        self.assertLess(summer_rain_straw(cold, 21), 0.35)

    def test_shrub_candidates_without_local_vector_tiles_match_near_layout(self):
        distant = self.sward.scrub
        self.assertIsNotNone(distant)
        self.cover.source.receipts = ({"kind": "vector", "tile": (14, 9330, 9169)},)
        close = RockyScrub.place(
            self.cover,
            self.sward.domain,
            self.sward.exposure,
            self.sward.straw,
            self.sward.seed,
        )
        self.assertIsNotNone(close)
        np.testing.assert_array_equal(distant.xy, close.xy)
        np.testing.assert_array_equal(distant.named, close.named)

    def test_shrub_instances_and_filtered_cover_follow_the_same_anchors(self):
        xy = np.array([[-12.0, 0.0], [14.0, 8.0]])
        marks = np.array([[0.007, 0.8, 0.0], [0.03, 0.5, 0.0]])
        base = np.array([[-40, -40, 2], [40, -40, 2], [40, 40, 2], [-40, 40, 2]])
        surfaces = {"ground": (base, np.array([[0, 1, 2], [0, 2, 3]]))}
        with patch(
            "outshine.vegetation.rocky_scrub.tile_sites", return_value=[(xy, marks)]
        ):
            scrub = self.sward.scrub
        self.assertIsNotNone(scrub)
        eye = np.array([0.0, 0.0, 3.65])
        far_eye = np.array([-210.0, 0.0, 3.65])
        batches = {
            profile: (mesh, rows)
            for profile, _, mesh, rows in scrub.woody(surfaces, eye)
        }
        self.assertEqual(set(batches), {flavescens.PROFILE, "dry-rocky-scrub-1"})
        named_mesh, placement = batches[flavescens.PROFILE]
        self.assertIn(flavescens.LEAVES, named_mesh)
        np.testing.assert_allclose(placement[0, :3], [-12, 0, 1.988])
        self.assertEqual(list(scrub.woody(surfaces, far_eye)), [])
        np.testing.assert_allclose(scrub.grass_share(xy), 0.29)
        np.testing.assert_allclose(scrub.grass_share(xy + [0, 3]), 1)
        raster = np.zeros((20, 20, 4), dtype="f4")
        transform = (-40.0, -40.0, 0.0125, 0.0125)
        near = scrub.overlay(
            raster, np.array([4, 4]), transform, eye, np.ones(400, dtype=bool)
        )
        far = scrub.overlay(
            raster, np.array([4, 4]), transform, far_eye, np.ones(400, dtype=bool)
        )
        np.testing.assert_array_equal(near[..., 3] > 0, far[..., 3] > 0)
        self.assertGreater(far[..., 3].sum(), 2 * near[..., 3].sum())
        self.assertEqual(far[10, 10, 3], 0)


if __name__ == "__main__":
    unittest.main()
