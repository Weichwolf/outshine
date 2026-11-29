import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np
from outshine import Camera, WeatherSeries, render_png
from outshine.rendering.image import _needs_sky_archive
from outshine.weather.cloud_profile import NOISE_PERIOD_KM, observed_cloud_profile
from outshine.weather.visibility import RAIN_EXTINCTION, rain_veil

from lib.tests.fixtures.weather.catalog import PILOT
from lib.tests.fixtures.weather.era5 import load_era5_series

TOREADORA = PILOT.with_name("toreadora-2023-08-21-era5.json")


def series(**overrides):
    return WeatherSeries(
        **(
            {
                "elevation_m": 1250,
                "times": [
                    "2025-12-31T23:00Z",
                    "2026-01-01T00:00Z",
                    "2026-01-01T02:00Z",
                ],
                "temperature_c": [8, 10, 12],
                "dew_point_c": [8, 8, 8],
                "cloud_cover": [0.2, 0.8, 0.3],
                "cloud_cover_low": [0.2, 0.8, 0.1],
                "cloud_cover_mid": [0, 0, 0.2],
                "cloud_cover_high": [0, 0, 0],
                "rain_mm_h": [0, 2, 0.1],
                "wind_east_m_s": [0, 10, -10],
                "wind_north_m_s": [6, 0, 0],
            }
            | overrides
        )
    )


class WeatherSeriesTest(unittest.TestCase):
    def test_interpolates_rates_and_integrates_wind_across_midnight(self):
        weather = series()
        first = weather.at(datetime.fromisoformat("2026-01-01T00:30+01:00"))
        self.assertEqual(
            (first.temperature_c, first.rain_mm_h, first.cloud_cover), (9, 1, 0.5)
        )
        np.testing.assert_allclose(
            (
                first.wind_east_m_s,
                first.wind_north_m_s,
                first.drift_east_km,
                first.drift_north_km,
            ),
            (5, 3, 4.5, 8.1),
        )
        following = weather.at(datetime.fromisoformat("2026-01-01T01:00Z"))
        self.assertEqual(following.drift_east_km, 36)
        self.assertEqual(
            weather.at(datetime.fromisoformat("2026-01-01T02:00Z")).rain_mm_h, 0.1
        )
        with self.assertRaisesRegex(ValueError, "outside"):
            weather.at(datetime.fromisoformat("2026-01-01T02:01Z"))
        with self.assertRaisesRegex(ValueError, "must increase"):
            series(times=["2026-01-01T00:00Z"] * 3)

    def test_cloud_advection_and_wrap_are_geographic(self):
        weather = series()
        before = datetime.fromisoformat("2025-12-31T23:29Z")
        after = before + timedelta(minutes=2)
        state0, state1 = weather.at(before), weather.at(after)
        first = observed_cloud_profile(state0, 180, 12, (0, 0), 2083)
        across = observed_cloud_profile(state0, -180, 12, (0, 0), 2083)
        later = observed_cloud_profile(state1, 180, 12, (0, 0), 2083)
        np.testing.assert_allclose(first.origin_km, across.origin_km)
        drift = np.array(
            (
                state1.drift_east_km - state0.drift_east_km,
                state1.drift_north_km - state0.drift_north_km,
            )
        )
        np.testing.assert_allclose(
            np.remainder(np.array(first.origin_km) - later.origin_km, NOISE_PERIOD_KM),
            drift,
        )
        self.assertEqual(first.archive_key[0], 3)
        self.assertNotEqual(first.archive_key, later.archive_key)
        self.assertLess(first.layer[0], first.layer[1])

    def test_public_camera_resolves_timed_weather_before_rendering(self):
        camera = Camera(52, -1, 90)
        utc = datetime.fromisoformat("2025-12-31T23:30Z")
        with patch("outshine.rendering.image.render_scene") as render:
            render_png(
                camera, "sky.png", backend="glsl", time=utc, weather_series=series()
            )
        place, config, output = render.call_args.args
        self.assertEqual(output, "sky.png")
        self.assertEqual(config["utc"], utc.isoformat())
        self.assertEqual(place["observed_weather"]["rain_mm_h"], 1)
        self.assertEqual(place["observed_weather"]["drift_east_km"], 4.5)
        self.assertTrue(_needs_sky_archive(place, config, "glsl"))

    def test_era5_rain_uses_preceding_hour_midpoint(self):
        document = json.loads(TOREADORA.read_text())
        state = load_era5_series(TOREADORA).at(
            datetime.fromisoformat("2023-08-21T21:30Z")
        )
        index = document["hourly"]["time"].index("2023-08-21T22:00")
        self.assertEqual(state.rain_mm_h, document["hourly"]["rain"][index])
        self.assertEqual(state.cloud_cover, 1)
        layer = rain_veil(state.elevation_m, 4.19, state.rain_mm_h)
        self.assertAlmostEqual(layer.extinction_per_km, RAIN_EXTINCTION * 2.1**0.63)
        self.assertGreater(layer.top_km, 4.19)
