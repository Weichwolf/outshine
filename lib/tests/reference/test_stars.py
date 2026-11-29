import json
import unittest
from datetime import datetime
from math import tan
from types import SimpleNamespace

import numpy as np
from outshine.rendering.sky_environment import SkyEnvironment
from outshine.rendering.stars import _flux, _splat, visible_stars
from outshine.world.celestial import celestial_bodies
from outshine.world.scene import direction
from outshine.world.stars import hipparcos_catalog, stellar_directions

from lib.tests.fixtures.weather.catalog import PILOT


class HipparcosTest(unittest.TestCase):
    def test_pinned_catalogue_and_airless_directions_match_astropy_altaz(self):
        catalogue = hipparcos_catalog()
        self.assertEqual(len(catalogue), 25_713)
        self.assertTrue(np.all(np.diff(catalogue["hip"]) > 0))
        self.assertEqual(catalogue["magnitude"].max(), 7.5)
        self.assertLess(catalogue["dec"].min(), -89)
        self.assertGreater(catalogue["dec"].max(), 89)
        reference = json.loads(PILOT.with_name("hipparcos-altaz.json").read_text())
        for case in reference["cases"]:
            with self.subTest(observer=case["observer"], utc=case["utc"]):
                stars = case["stars"]
                hips = [star["hip"] for star in stars]
                entries = catalogue[np.searchsorted(catalogue["hip"], hips)]
                np.testing.assert_array_equal(entries["hip"], hips)
                np.testing.assert_array_equal(
                    entries["magnitude"], [s["vmag"] for s in stars]
                )
                utc = datetime.fromisoformat(case["utc"])
                sky = celestial_bodies(*case["observer"], utc)
                actual = stellar_directions(sky.astrom, entries)
                az, el = np.deg2rad(
                    [[s["azimuth_deg"], s["elevation_deg"]] for s in stars]
                ).T
                expected = np.column_stack(
                    (np.sin(az) * np.cos(el), np.cos(az) * np.cos(el), np.sin(el))
                )
                error = np.arctan2(
                    np.linalg.norm(np.cross(actual, expected), axis=1),
                    np.sum(actual * expected, axis=1),
                )
                self.assertLess(np.rad2deg(error).max(), 0.005)

    def test_pixel_flux_uses_the_johnson_magnitude_ratio(self):
        sizes = (40, 28)
        points = np.array([[8.1, 10.7], [29.34, 18.56]])
        flux = np.repeat(_flux(np.array([0, 5]))[:, None], 3, axis=1)
        canvas = _splat(points, flux, size=sizes)
        measured = np.array([canvas[:, :20, 1].sum(), canvas[:, 20:, 1].sum()])
        np.testing.assert_allclose(measured, [1.0, 0.01], rtol=1e-6)
        self.assertAlmostEqual(float(measured[0] / measured[1]), 100.0, places=4)

    def test_daylight_cloud_attenuation_and_sky_brightness_change_visibility(self):
        sky = celestial_bodies(
            -36.98708477,
            174.47616479,
            5.338,
            datetime.fromisoformat("2025-05-27T12:00:00Z"),
        )
        world = SimpleNamespace(
            celestial=sky,
            sun=sky.sun.direction,
            look=direction(205, 32),
            focal=360 / tan(np.deg2rad(35)),
            eye=(0, 0, 5.338),
            source=SimpleNamespace(datum=0),
            aerosol_extinction=0,
            clouds=None,
        )
        rural = visible_stars(world).radiance
        urban = visible_stars(world, sky_brightness=18).radiance
        self.assertGreater(rural.sum(), 0)
        self.assertLess(urban.sum(), 0.45 * rural.sum())
        world.clouds = object()
        opaque = SkyEnvironment(
            np.zeros((8, 16, 3)), 0.0, cloud_transmission=np.zeros((8, 16, 1))
        )
        self.assertIsNone(visible_stars(world, opaque))
        self.assertIsNone(visible_stars(world))
        world.clouds = None
        world.sun = (0, 1, 0)
        self.assertIsNone(visible_stars(world))
