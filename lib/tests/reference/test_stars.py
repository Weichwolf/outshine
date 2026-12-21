import json
import unittest
from datetime import datetime
from math import tan
from types import SimpleNamespace

import numpy as np
from outshine.rendering.sky_environment import (
    V_LUMA,
    V_ZERO_IRRADIANCE,
    SkyEnvironment,
    apply_sky_brightness_floor,
    sky_brightness_radiance,
)
from outshine.rendering.stars import (
    _flux,
    _pixel_solid_angle,
    _splat,
    star_samples,
    visible_stars,
)
from outshine.world.celestial import celestial_bodies
from outshine.world.stars import hipparcos_catalog, stellar_directions
from outshine.world.view import direction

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
        focal = 18
        flux = V_ZERO_IRRADIANCE * np.repeat(
            _flux(np.array([0, 5]))[:, None], 3, axis=1
        )
        canvas = _splat(points, flux, focal, size=sizes)
        rows, cols = np.indices(canvas.shape[:2])
        area = _pixel_solid_angle(cols - sizes[0] / 2, rows - sizes[1] / 2, focal)
        integrated = canvas[..., 1] * area
        measured = np.array([integrated[:, :20].sum(), integrated[:, 20:].sum()])
        np.testing.assert_allclose(measured, [5.03e-11, 5.03e-13], rtol=0.002, atol=0)
        self.assertAlmostEqual(float(measured[0] / measured[1]), 100.0, places=4)

    def _night_world(self):
        sky = celestial_bodies(
            -36.98708477,
            174.47616479,
            5.338,
            datetime.fromisoformat("2025-05-27T12:00:00Z"),
        )
        return SimpleNamespace(
            celestial=sky,
            sun=sky.sun.direction,
            look=direction(205, 32),
            focal=360 / tan(np.deg2rad(35)),
            eye=(0, 0, 5.338),
            frame=SimpleNamespace(datum=0),
            aerosol_extinction=0,
            clouds=None,
        )

    def test_star_projection_keeps_kernel_fringe_and_rejects_rear_rays(self):
        world = self._night_world()
        world.look = direction(0., 0.)
        world.focal = 500.
        # A star two pixels outside the right edge still contributes to the frame.
        rays = np.array([[642., 500., 20.], [644., 500., 20.], [0., -500., 20.],
                         [0., 500., 362.], [0., 500., 364.]])
        rays /= np.linalg.norm(rays, axis=1, keepdims=True)
        points, flux = star_samples(world, None, rays)
        np.testing.assert_allclose(points, [[1282., 380.], [640., 722.]])
        self.assertTrue(np.all(flux > 0))

    def test_instanced_stars_follow_the_camera_and_preserve_attenuated_flux(self):
        from outshine.rendering.glsl_stars import StarLayer
        from outshine.rendering.image import gl_context

        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        self.addCleanup(ctx.release)
        world = self._night_world()
        cloud = SkyEnvironment(
            np.ones((8, 16, 3)), 0., cloud_transmission=np.full((8, 16, 1), .2)
        )
        with StarLayer(ctx, world.celestial) as layer:
            for heading, height, environment in [(205, 5., None), (40, 2150., cloud), (205, 5., None)]:
                world.clouds = object() if environment is not None else None
                world.look = direction(heading, 32)
                world.eye = (0., 0., height)
                expected = visible_stars(world, environment).radiance
                image = layer.project(world, environment)
                actual = np.frombuffer(image.read(), dtype="f4").reshape(expected.shape)
                self.assertGreater(expected.sum(), 0)
                np.testing.assert_allclose(actual, expected, rtol=2e-5, atol=1e-18)
            world.look = direction(0, -89)
            self.assertIsNone(layer.project(world, None))

    def test_cloud_transmission_attenuates_stars_without_rescaling_their_flux(self):
        world = self._night_world()
        rural = visible_stars(world).radiance
        self.assertGreater(rural.sum(), 0)
        world.clouds = object()
        cloud = SkyEnvironment(
            np.ones((8, 16, 3)), 0.0, cloud_transmission=np.full((8, 16, 1), 0.2)
        )
        np.testing.assert_allclose(
            visible_stars(world, cloud).radiance, rural * 0.2, rtol=1e-6, atol=0
        )
        opaque = SkyEnvironment(
            np.zeros((8, 16, 3)), 0.0, cloud_transmission=np.zeros((8, 16, 1))
        )
        self.assertIsNone(visible_stars(world, opaque))
        self.assertIsNone(visible_stars(world))
        world.clouds = None
        world.sun = (0, 1, 0)
        np.testing.assert_array_equal(visible_stars(world).radiance, rural)

    def test_measured_sky_brightness_sets_only_a_minimum_visible_sky_radiance(self):
        floor = sky_brightness_radiance(18.0)
        self.assertAlmostEqual(floor / sky_brightness_radiance(23.0), 100.0)
        sky = np.zeros((4, 2, 3), dtype="f4")
        sky[3, 0] = (2, 3, 4)
        brighter = apply_sky_brightness_floor(sky, floor)
        np.testing.assert_array_equal(brighter[:2], sky[:2])
        np.testing.assert_array_equal(brighter[3, 0], sky[3, 0])
        np.testing.assert_allclose(
            brighter[2] @ V_LUMA, [floor, floor], rtol=1e-6, atol=0
        )
        self.assertEqual(float(sky[2].max()), 0.0)
