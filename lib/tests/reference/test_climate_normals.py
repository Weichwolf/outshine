import json
import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.vegetation.open_ground import OpenGroundHabitat
from outshine.weather.climate_normals import (
    CLIMATE_NORMALS_PATH,
    MONTH_DAYS,
    climate_normals,
    woody_water_deficit,
)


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

    def test_montane_ground_cover_uses_the_growing_season_temperature(self):
        def sample(elevation, heat):
            source = SimpleNamespace(
                lat=40., lon=-107., datum=elevation, metres=np.array([85_000., 111_132.]),
            )
            climate = SimpleNamespace(sample=lambda *_: SimpleNamespace(
                annual_balance=np.array([0.42]),
                warmest_temperature=np.array([heat]),
                seasonal_balance=np.array([0.2]),
                seasonal_temperature=np.array([heat]),
            ))
            return OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, 7, climate,
            ).sample(np.zeros((1, 2)))

        foothill, montane, cold = (sample(elevation, heat) for elevation, heat in (
            (1200, 20), (2400, 20), (2400, -5),
        ))
        np.testing.assert_array_equal(montane.turf, foothill.turf)
        self.assertGreater(montane.turf[0], 0.15)
        self.assertLess(cold.turf[0], 0.05 * montane.turf[0])

    def test_dateline_and_calendar_boundary_are_continuous(self):
        normals = climate_normals()
        latitude = np.array((-35, 37, 65))
        west = normals.sample(latitude, -180 + 1e-5, 1.0)
        east = normals.sample(latitude, 180 - 1e-5, 13.0)
        np.testing.assert_allclose(west, east, atol=1e-3)

    def test_seasonal_root_zone_distinguishes_equal_annual_precipitation(self):
        temperature = np.array([-4., -3., 0., 7., 12., 17., 19., 18., 14., 8., 2., -2.])[:, None, None]
        demand = np.array([0., 0., 10., 36., 68., 96., 102., 92., 66., 41., 10., 0.])[:, None, None]
        rain = np.array([30., 30., 30., 30., 60., 100., 100., 70., 40., 30., 30., 30.])[:, None, None]
        winter_rain = np.roll(rain, 6, axis=0)
        wet, dry = (
            woody_water_deficit(precipitation / MONTH_DAYS, demand / MONTH_DAYS, temperature)
            for precipitation in (rain, winter_rain)
        )
        self.assertGreater(dry[0].item() - wet[0].item(), 80.0)
        self.assertGreater(dry[1].item(), wet[1].item())
        rolled = woody_water_deficit(
            np.roll(rain, 6, axis=0) / MONTH_DAYS, np.roll(demand, 6, axis=0) / MONTH_DAYS,
            np.roll(temperature, 6, axis=0),
        )
        np.testing.assert_allclose(rolled, wet)
