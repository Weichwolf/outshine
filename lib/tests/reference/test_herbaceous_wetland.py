import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation import herbaceous_wetland as wetland
from outshine.vegetation.open_cover import RegionalOpenCover


def slope(lower, upper):
    xy = np.array(((lower, -6), (upper, -6), (upper, 6), (lower, 6)))
    return np.column_stack((xy, 0.12 * xy[:, 0])), np.array(((0, 1, 2), (0, 2, 3)))


class HerbaceousWetlandTest(unittest.TestCase):
    def test_satellite_wetland_roots_and_cover_respect_fitted_contacts(self):
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.array((120_000.0, 120_000.0)),
            features=[
                (
                    "landcover",
                    shapely.box(-30, -12, 35, 12),
                    {
                        "class": "grass",
                        "subclass": "meadow",
                    },
                ),
                ("building", shapely.box(17, -3, 20, 3), {}),
                (
                    "transportation",
                    shapely.LineString([(-23, -20), (-23, 20)]),
                    {"class": "track", "surface": "unpaved"},
                ),
            ],
        )
        atlas = SimpleNamespace(
            evidence_windows=lambda *_: [(-0.0004, -0.0004, 0.0004, 0.0004)],
            land_cells=lambda lat, lon: (
                np.select(
                    [lon < -0.00025, lon < -0.00012, lon >= 0.00020],
                    [10, 30, 80],
                    default=90,
                ),
                np.full(lat.shape, wetland.PANTANAL),
            ),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 6, 1, tzinfo=UTC))
        water = shapely.box(8, -3, 13, 3)
        creek = SimpleNamespace(footprint=water)
        sample = SimpleNamespace(ecoregion_id=wetland.PANTANAL, biome_id=9)
        habitat = wetland.HerbaceousWetland.from_scene(cover, (creek,), sample)
        self.assertIsNotNone(habitat)

        road = shapely.box(-1, -6, 1, 6)
        surfaces = {"meadow": slope(-30, 35), "unpaved road": slope(-1, 1)}
        points = np.column_stack(([-28, -8, 0, 7.99, 10, 15, 18, 28], np.zeros(8)))
        marks = np.zeros((len(points), 3))
        eye = np.array([0, 0, 1.7])
        with patch.object(wetland, "tile_sites", return_value=[(points, marks)]):
            xy, _, z, clearance = habitat.sites(surfaces, eye, 2083)
            np.testing.assert_allclose(xy[:, 0], [-8, 7.99, 15])
            np.testing.assert_allclose(z, xy[:, 0] * 0.12)
            self.assertAlmostEqual(clearance[1], 0.01)
            batches = list(habitat.batches(surfaces, eye, 2083))
            self.assertTrue(batches)
            vertices = np.concatenate([vertices for _, vertices, _ in batches])
            self.assertFalse(
                shapely.intersects_xy(road | water, *vertices[:, :2].T).any()
            )
            self.assertEqual(
                list(habitat.batches(surfaces, eye, 2083, snow_depth_m=1)), []
            )

        landscape = habitat.landscape(2083)
        self.assertNotIn("unpaved road", landscape.materials)
        self.assertGreater(landscape.detail.pixels[:, :, 3].max(), 160)
        mixed = habitat.landscape(2083, upland_grass=(0.18, 0.88))

        def pixel(raster, x, y):
            west, south, east_scale, north_scale = raster.transform
            height, width = raster.pixels.shape[:2]
            col, row = np.floor(
                [(x - west) * east_scale * width, (y - south) * north_scale * height]
            ).astype(int)
            return raster.pixels[row, col]

        for original, composed in ((landscape, mixed), (landscape.detail, mixed.detail)):
            self.assertLessEqual(pixel(original, -26, -35)[3], 12)
            self.assertGreater(pixel(composed, -26, -35)[3], 60)
            np.testing.assert_array_equal(pixel(composed, -23, 0), pixel(original, -23, 0))
            np.testing.assert_array_equal(pixel(composed, -34, 0), 0)
            np.testing.assert_array_equal(pixel(composed, 0, 24), pixel(original, 0, 24))
        np.testing.assert_array_equal(pixel(mixed.detail, 18, 0), pixel(landscape.detail, 18, 0))
        floodplain = habitat.landscape(2083, woodland_view=(eye, 760))
        floodplain_with_upland = habitat.landscape(
            2083, woodland_view=(eye, 760), upland_grass=(0.18, 0.88),
        )
        np.testing.assert_array_equal(floodplain.pixels, floodplain_with_upland.pixels)
        np.testing.assert_array_equal(floodplain.detail.pixels, floodplain_with_upland.detail.pixels)
        strength = habitat.confidence(np.array([[-26, 0], [-12, 0], [-5, 0]]))
        self.assertEqual(strength[0], 0)
        self.assertTrue(0 < strength[1] < strength[2])
        points = np.array([[-34, 0], [-25, 0], [26, 0]])
        near = habitat.floodplain_cover(points, 2083, eye, 760)
        distant = habitat.floodplain_cover(points, 2083, eye + [0, 0, 2400], 760)
        self.assertLess(near[0, 1], distant[0, 1])
        self.assertGreater(near[1, 3], 0.6)
        np.testing.assert_array_equal(near[2], 0)

    def test_cool_wetland_season_tracks_hemisphere(self):
        profile = SimpleNamespace(ecoregion_id=123, biome_id=4)
        north = SimpleNamespace(lat=49)
        south = SimpleNamespace(lat=-49)
        summer, straw = wetland.season(north, profile, 7)
        winter, dead = wetland.season(north, profile, 1)
        self.assertGreater(summer, winter)
        self.assertLess(straw, dead)
        self.assertEqual(wetland.season(south, profile, 1), (summer, straw))
