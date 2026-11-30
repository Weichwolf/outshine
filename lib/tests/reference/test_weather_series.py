import json
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine import Camera, WeatherSeries, render_png
from outshine.materials.detail_coordinates import METRES_PER_DEGREE, DetailFrame
from outshine.rendering.image import _needs_sky_archive
from outshine.rendering.snow import _particle_offsets, ground_snow, visible_snow
from outshine.weather.air_profile import aerosol_extinction, direct_sun_transmission
from outshine.weather.cloud_profile import (
    NOISE_PERIOD_KM,
    TIMED_RECIPE_VERSION,
    cloud_base_km,
    observed_cloud_profile,
)
from outshine.weather.visibility import (
    RAIN_EXTINCTION,
    SNOW_EXTINCTION,
    SNOW_FALL_SPEED_M_S,
    ground_fog,
    precipitation_veil,
)

from lib.tests.fixtures.weather.catalog import PILOT
from lib.tests.fixtures.weather.era5 import load_era5_series

TOREADORA = PILOT.with_name("toreadora-2023-08-21-era5.json")
KIRIGAMINE = PILOT.with_name("kirigamine-2025-03-snow.json")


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
        self.assertEqual(first.archive_key[0], TIMED_RECIPE_VERSION)
        self.assertNotEqual(first.archive_key, later.archive_key)
        self.assertLess(first.layer[0], first.layer[1])

    def test_cajas_cloud_bands_follow_thermodynamic_base_and_vary_independently(self):
        weather = load_era5_series(TOREADORA)
        previous, following = (
            weather.at(datetime.fromisoformat(value))
            for value in ("2023-08-21T22:00Z", "2023-08-21T23:00Z")
        )
        first, last = (
            observed_cloud_profile(state, -79.22, -2.78, (0, 0), 2083)
            for state in (previous, following)
        )
        self.assertAlmostEqual(
            first.bands[0].bottom_km, cloud_base_km(**previous.surface_weather)
        )
        self.assertAlmostEqual(
            last.bands[0].bottom_km, cloud_base_km(**following.surface_weather)
        )
        self.assertLess(first.bands[0].top_km, first.bands[1].bottom_km)
        self.assertLess(first.bands[1].top_km, first.bands[2].bottom_km)
        self.assertEqual(
            [band[:2] for band in first.bands[1:]],
            [band[:2] for band in last.bands[1:]],
        )
        self.assertGreater(
            first.bands[0].extinction_per_km, last.bands[0].extinction_per_km
        )
        self.assertEqual(first.veil_layer().bottom_km, first.bands[0].bottom_km)

        dry = series(
            cloud_cover=[0] * 3,
            cloud_cover_low=[0] * 3,
            cloud_cover_mid=[0] * 3,
            cloud_cover_high=[0] * 3,
        ).at(datetime.fromisoformat("2025-12-31T23:00Z"))
        profile = observed_cloud_profile(dry, 0, 0, (0, 0), 2083)
        self.assertEqual([band.extinction_per_km for band in profile.bands], [0] * 3)

    def test_near_total_upper_cloud_creates_only_a_small_unresolved_low_fraction(self):
        state = series(
            cloud_cover=[1] * 3,
            cloud_cover_low=[0] * 3,
            cloud_cover_mid=[0] * 3,
            cloud_cover_high=[0.999] * 3,
        ).at(datetime.fromisoformat("2025-12-31T23:00Z"))
        profile = observed_cloud_profile(state, 0, 0, (0, 0), 2083)
        self.assertAlmostEqual(profile.bands[0].extinction_per_km, 0.0055)
        self.assertEqual(profile.bands[1].extinction_per_km, 0)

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
        layer = precipitation_veil(state.elevation_m, 4.19, state.rain_mm_h)
        self.assertAlmostEqual(layer.extinction_per_km, RAIN_EXTINCTION * 2.1**0.63)
        self.assertGreater(layer.top_km, 4.19)

    def test_snowfall_and_deposit_are_independent_inputs(self):
        series = load_era5_series(KIRIGAMINE)
        measured = series.at(datetime.fromisoformat("2025-03-03T00:00Z"))
        strongest = series.at(datetime.fromisoformat("2025-03-03T01:30Z"))
        self.assertEqual(measured.snow_depth_m, 0.31)
        self.assertEqual(strongest.snowfall_cm_h, 3.15)
        self.assertGreater(strongest.snow_depth_m, measured.snow_depth_m)
        rain = precipitation_veil(1637, 1.82, 0.4)
        mixed = precipitation_veil(1637, 1.82, 0.4, strongest.snowfall_cm_h)
        self.assertAlmostEqual(
            mixed.extinction_per_km - rain.extinction_per_km,
            3.15 * SNOW_EXTINCTION,
        )
        self.assertEqual(ground_snow("water", 0.4), 0)
        self.assertEqual(ground_snow("distant terrain", 0), 0)
        self.assertGreater(
            ground_snow("distant terrain", 0.04), ground_snow("distant terrain", 0.01)
        )

    def test_flake_motion_follows_integrated_wind_and_gravity(self):
        samples = np.array([[0.32, 0.35, 0.41, 0.0, 0.5, 0.3, 0.4]])
        eye = np.array((0.0, 0.0, 0.0))
        frame = DetailFrame(np.zeros(3), np.ones(3))
        first, _ = _particle_offsets(samples, frame, eye, (0.0, 0.0), 0.0)
        second, _ = _particle_offsets(samples, frame, eye, (0.1, -0.2), 0.5)
        np.testing.assert_allclose(
            second - first, [[0.1, -0.2, -0.5 * SNOW_FALL_SPEED_M_S]], atol=1e-9
        )
        east = DetailFrame(np.array([180 * METRES_PER_DEGREE[0], 0, 0]), np.ones(3))
        west = DetailFrame(-east.origin, east.scale)
        a, _ = _particle_offsets(samples, east, eye, (0.0, 0.0), 0.0)
        b, _ = _particle_offsets(samples, west, eye, (0.0, 0.0), 0.0)
        np.testing.assert_allclose(a, b, atol=1e-8)

    def test_fog_interpolates_extinction_and_depth_independently(self):
        clock = datetime.fromisoformat("2025-12-31T23:30Z")
        self.assertEqual(series().at(clock).fog_extinction_per_km, 0)
        weather = series(
            fog_depth_m=[80, 120, 90],
            fog_extinction_per_km=[0, 2, 0.3],
        ).at(clock)
        self.assertEqual(weather.fog_depth_m, 100)
        self.assertEqual(weather.fog_extinction_per_km, 1)
        layer = ground_fog(
            weather.elevation_m, weather.fog_depth_m, weather.fog_extinction_per_km
        )
        self.assertAlmostEqual(layer.top_km, 1.35)
        self.assertAlmostEqual(layer.parameters(weather.elevation_m)[0], 0.25)
        with self.assertRaisesRegex(ValueError, "weather series samples or units"):
            series(fog_extinction_per_km=[0, 0.2, 0])

        record = json.loads(
            PILOT.with_name("innsbruck-2026-01-31-fog.json").read_text()
        )
        fog_series = WeatherSeries(**record["series"])
        mist, clearing = (
            fog_series.at(datetime.fromisoformat(capture["utc"]))
            for capture in record["captures"]
        )
        self.assertEqual(mist.fog_depth_m, 152.4)
        self.assertAlmostEqual(mist.fog_extinction_per_km, 0.449359841)
        self.assertEqual(clearing.fog_extinction_per_km, 0)

    def test_aerosol_column_uses_its_own_instrument_elevation(self):
        clock = datetime.fromisoformat("2025-12-31T23:30Z")
        weather = series(
            aerosol_optical_depth_550=[0.1, 0.3, 0.0], aerosol_elevation_m=230
        ).at(clock)
        self.assertAlmostEqual(weather.aerosol_optical_depth_550, 0.2)
        self.assertEqual(weather.aerosol_elevation_m, 230)
        beta = aerosol_extinction(
            "clear", weather.aerosol_optical_depth_550, weather.aerosol_elevation_m
        )
        reference = direct_sun_transmission(230, 1, 0)[1]
        observed = direct_sun_transmission(230, 1, beta)[1]
        self.assertAlmostEqual(-np.log(observed / reference), 0.2, places=6)
        self.assertIsNone(series().at(clock).aerosol_optical_depth_550)
        self.assertEqual(aerosol_extinction("haze"), 0.04)
        self.assertEqual(aerosol_extinction("haze", 0.0, 230), 0.0)
        with self.assertRaisesRegex(ValueError, "aerosol optical depth samples"):
            series(aerosol_optical_depth_550=[0.1, -0.3, 0.0])

    def test_snow_geometry_is_repeatable_and_absent_for_dry_weather(self):
        clock = datetime.fromisoformat("2025-03-03T02:30Z")
        weather = load_era5_series(KIRIGAMINE).at(clock)
        world = SimpleNamespace(
            weather_state=weather,
            submerged=None,
            detail_frame=DetailFrame(np.zeros(3), np.ones(3)),
            utc=clock,
            eye=np.array((0.0, 0.0, 0.0)),
            look=np.array((0.0, 1.0, 0.0)),
            source=SimpleNamespace(datum=weather.elevation_m),
            visibility_layers=[precipitation_veil(weather.elevation_m, 1.8, 0, 2.87)],
        )
        vertices, faces = visible_snow(world, 2083)
        self.assertGreater(len(faces), 50)
        self.assertTrue(np.isfinite(vertices).all())
        np.testing.assert_array_equal(vertices, visible_snow(world, 2083)[0])
        world.weather_state = series().at(datetime.fromisoformat("2025-12-31T23:30Z"))
        self.assertIsNone(visible_snow(world, 2083))
