import json
import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.vegetation.open_ground import OpenGroundHabitat
from outshine.weather.climate_normals import CLIMATE_NORMALS_PATH, climate_normals


class ClimateNormalsTests(unittest.TestCase):
    def test_bundled_weather_grid_matches_its_receipt(self):
        receipt = json.loads(CLIMATE_NORMALS_PATH.with_suffix(".json").read_bytes())
        normals = climate_normals()
        self.assertEqual(normals.receipt["sha256"], receipt["sha256"])
        self.assertEqual(normals.receipt["url"], receipt["source"])

    def test_weather_distinguishes_dry_and_humid_terrain_at_the_same_latitude(self):
        def ground(longitude):
            source = SimpleNamespace(
                lat=35.5, lon=longitude, datum=600, metres=np.array([90_000, 111_000]),
            )
            return OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, 5.5, climate_normals(),
            ).sample(np.zeros((1, 2)))

        humid, dry = ground(-83.8), ground(-106.2)
        self.assertGreater(humid.abundance[0] - dry.abundance[0], 0.25)
        self.assertGreater(humid.turf[0], dry.turf[0])
        self.assertLess(humid.straw[0], dry.straw[0])

    def test_curing_does_not_move_plant_roots(self):
        source = SimpleNamespace(
            lat=35.6067, lon=-83.7791, datum=584, metres=np.array([90_000, 111_000]),
        )
        dormant, growing = [
            OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, month, climate_normals(),
            ).sample(np.zeros((1, 2)))
            for month in (1.5, 5.5)
        ]
        np.testing.assert_array_equal(dormant.abundance, growing.abundance)
        np.testing.assert_array_equal(dormant.turf, growing.turf)
        self.assertGreater(dormant.straw[0] - growing.straw[0], 0.3)

    def test_dateline_and_calendar_boundary_are_continuous(self):
        normals = climate_normals()
        latitude = np.array((-35, 37, 65))
        west = normals.sample(latitude, -180 + 1e-5, 1.0)
        east = normals.sample(latitude, 180 - 1e-5, 13.0)
        np.testing.assert_allclose(west, east, atol=1e-3)
