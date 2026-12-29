import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.sky_environment import (
    AIRGLOW_TWILIGHT_END,
    AIRGLOW_TWILIGHT_START,
    CLOUD_ENVIRONMENT_SIZE,
    SKY_ENVIRONMENT_SIZE,
    V_LUMA,
    SkyEnvironment,
    airglow_profile,
    diffuse_coefficients,
    load_environment,
    sample_radiance,
    save_environment,
    scene_sky_radiance,
    sky_brightness_radiance,
    terrain_airlight,
)
from outshine.weather.air_profile import (
    AEROSOL_HEIGHT_KM,
    EARTH_RADIUS_KM,
    aerosol_extinction,
    column_transmission,
    direct_sun_transmission,
)
from outshine.weather.cloud_profile import (
    SUN_MAP_SIZE,
    WIND_KM_S,
    CloudBand,
    CloudProfile,
    cloud_profile,
)
from outshine.weather.solar import solar_disk_transport


class SkyEnvironmentTest(unittest.TestCase):
    def test_airglow_zenith_calibration_and_twilight(self):
        night = airglow_profile(360, 1000, 0, AIRGLOW_TWILIGHT_END)
        at_zenith = float(night[-1] @ V_LUMA)
        reference = sky_brightness_radiance(-2.5 * np.log10(165e-9 / 143.1685))
        self.assertAlmostEqual(at_zenith / reference, 1, places=4)
        self.assertGreater(night[215] @ V_LUMA, at_zenith)
        np.testing.assert_equal(night[90], 0)
        twilight = (AIRGLOW_TWILIGHT_END + AIRGLOW_TWILIGHT_START) * 0.5
        np.testing.assert_allclose(
            airglow_profile(360, 1000, 0, twilight), night * 0.5, rtol=1e-6, atol=0
        )
        np.testing.assert_equal(airglow_profile(360, 1000, 0, 0), 0)
        haze = airglow_profile(360, 1000, 0.04, AIRGLOW_TWILIGHT_END)
        self.assertLess(haze[215] @ V_LUMA, night[215] @ V_LUMA)

    def test_airglow_uses_angular_cloud_transmission_before_brightness_floor(self):
        radiance = np.zeros((4, 2, 3), dtype="f4")
        cloud = np.broadcast_to(
            np.array([0.0, 0.25], dtype="f4")[None, :, None], (4, 2, 1)
        )
        environment = SkyEnvironment(radiance, 0.0, cloud_transmission=cloud)
        world = SimpleNamespace(
            sun=(0, 0, -1),
            clouds=True,
            aerosol_extinction=0,
            eye=(0, 0, 0),
            frame=SimpleNamespace(datum=1000),
        )
        profile = airglow_profile(4, 1000, 0, -1)
        result = scene_sky_radiance(environment, world, {})
        np.testing.assert_array_equal(result[:, 0], radiance[:, 0])
        np.testing.assert_array_equal(result[:, 1], profile * 0.25)
        np.testing.assert_array_equal(
            scene_sky_radiance(environment, world, {"airglow_scale": 0}), radiance
        )
        legacy = SkyEnvironment(radiance, 0.0)
        np.testing.assert_array_equal(scene_sky_radiance(legacy, world, {}), radiance)
        floor = 21.0
        raised = scene_sky_radiance(
            environment, world, {"sky_brightness_mag_arcsec2": floor}
        )
        np.testing.assert_allclose(raised[2:] @ V_LUMA, sky_brightness_radiance(floor))

    def test_glazing_uses_scene_radiance_at_night(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        with context as ctx:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=glsl.shader(glsl.HERE / "reference.frag"),
            )
            vertices = [(-1, 0, -1), (1, 0, -1), (1, 0, 1), (-1, 0, 1)]
            draw = glsl.upload(
                ctx, program, "glass", vertices, [(0, 1, 2, 3)], [(0, 0, 0, 0, 1)]
            )
            projection = np.eye(4, dtype="f4")[[0, 2, 1, 3]]
            program["viewProjection"].write(projection.T.tobytes())
            # Pixel (4, 4) hits the vertical pane at (0.125, 0, 0.125).
            for name, value in (
                ("eyeKm", 6360.01),
                ("sun", (0, 0, 1)),
                ("glassIor", 1.5),
                ("surface", (0.0, 0.0, 0.0, 0.2)),
                ("veil", 1),
                ("skySpecularMap", 7),
                ("waterSky", 10),
            ):
                program[name].value = value
            textures = []
            for unit, rgb in (
                (0, (0, 0, 0)),
                (1, (1, 1, 1)),
                (7, (0, 0, 0)),
            ):
                texture = ctx.texture(
                    (1, 1), len(rgb), np.array(rgb, dtype="f4").tobytes(), dtype="f4"
                )
                texture.repeat_x = texture.repeat_y = False
                texture.use(unit)
                textures.append(texture)
            water_sky = ctx.texture_array((1, 1, 2), 3, bytes(24), dtype="f4")
            water_sky.use(10)
            textures.append(water_sky)
            target = ctx.simple_framebuffer((8, 8), components=4, dtype="f4")
            target.use()
            for rgb in ((0, 0, 0), (0.1, 0.4, 0.2)):
                textures[2].write(np.array(rgb, dtype="f4").tobytes())
                for angle in (0, 45, 75, 85):
                    theta = np.deg2rad(angle)
                    program["eye"].value = (
                        0.125 + np.sin(theta),
                        -np.cos(theta),
                        0.125,
                    )
                    # Sum successive internal returns from an uncoated plate.
                    incident = np.cos(theta)
                    refracted = np.cos(np.arcsin(np.sin(theta) / 1.5))
                    s = (incident - 1.5 * refracted) / (incident + 1.5 * refracted)
                    p = (1.5 * incident - refracted) / (1.5 * incident + refracted)
                    r = (s**2 + p**2) / 2
                    expected = np.array(rgb) * (r + (1 - r) ** 2 * r / (1 - r**2))
                    for stage in (0, 2):
                        program["glazingPass"].value = stage
                        draw.vao.render(instances=1)
                        image = np.frombuffer(
                            target.read(components=3, dtype="f4"), dtype="f4"
                        )
                        np.testing.assert_allclose(
                            image.reshape(8, 8, 3)[4, 4], expected, rtol=2e-5
                        )
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            for resource in (target, *textures):
                resource.release()
            draw.release()
            program.release()

    def test_cloud_veil_integrates_only_the_finite_path_to_a_surface(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        cloud = cloud_profile("overcast", -79.22, -2.78, (0, 0), 0, 2083)
        bottom, top, _, extinction = cloud.layer
        with context as ctx:
            program = ctx.program(
                vertex_shader=glsl.SCREEN,
                fragment_shader="#version 410 core\n"
                + glsl.shader(glsl.HERE / "cloud_veil.glsl")
                + """
out vec4 colour;
uniform vec3 veil;
uniform float eyeRadius, vertical, start, reach;
void main() { colour = vec4(cloudVeilDepth(veil, eyeRadius, vertical, start, reach)); }
""",
            )
            quad = ctx.vertex_array(program, [])
            target = ctx.simple_framebuffer((1, 1), components=4, dtype="f4")
            target.use()
            for altitude, vertical, start, reach in (
                (bottom - 0.015, 0.0, 0.0, 1.0),
                (bottom - 0.015, 0.1, 0.0, 0.05),
                (bottom - 0.015, 0.1, 0.0, 1.5),
                (bottom - 0.015, 1.0, 0.0, 0.6),
                (bottom + 0.2, 0.0, 0.0, 2.0),
                (bottom + 0.2, -0.2, 0.0, 2.0),
                (top + 0.1, -0.2, 0.0, 2.0),
                (bottom + 0.2, 0.1, 0.5, 1.5),
            ):
                with self.subTest(
                    altitude=altitude, vertical=vertical, start=start, reach=reach
                ):
                    radius = 6360 + altitude
                    program["eyeRadius"].value = radius
                    program["veil"].value = cloud.veil_parameters(altitude * 1000)
                    program["vertical"].value = vertical
                    program["start"].value = start
                    program["reach"].value = reach
                    quad.render(vertices=3)
                    actual = np.frombuffer(
                        target.read(components=1, dtype="f4"), dtype="f4"
                    )[0]
                    sample = start + (reach - start) * (np.arange(4096) + 0.5) / 4096
                    height = (
                        np.sqrt(radius**2 + sample * (2 * radius * vertical + sample))
                        - 6360
                    )
                    z = (height - bottom) / (top - bottom)
                    density = np.clip(z / 0.18, 0, 1) - np.clip((z - 0.58) / 0.42, 0, 1)
                    expected = float(
                        density.mean() * (reach - start) * 0.32 * extinction
                    )
                    self.assertAlmostEqual(actual, expected, delta=0.001)

    def test_sky_lookup_wraps_longitude_and_clamps_both_poles(self):
        width, height = SKY_ENVIRONMENT_SIZE
        longitude = np.pi * (1 - 2 * (np.arange(width) + 0.5) / width)
        latitude = np.pi * ((np.arange(height) + 0.5) / height - 0.5)
        x = np.cos(latitude)[:, None] * np.cos(longitude)
        y = np.cos(latitude)[:, None] * np.sin(longitude)
        z = np.broadcast_to(np.sin(latitude)[:, None], (height, width))
        radiance = 0.3 + 0.2 * np.stack((x, y, z), axis=-1)
        directions = np.array(
            [(1, 0, 0), (0, 1, 0), (-1, 1e-8, 0), (-1, -1e-8, 0), (0, 0, 1), (0, 0, -1)]
        )
        np.testing.assert_allclose(
            sample_radiance(radiance, directions), 0.3 + 0.2 * directions, atol=0.0013
        )

    def test_diffuse_kernel_preserves_uniform_light_and_orients_the_sky(self):
        width, height = SKY_ENVIRONMENT_SIZE
        latitude = np.pi * ((np.arange(height) + 0.5) / height - 0.5)
        base = np.array([0.22, 0.32, 0.45])
        gradient = np.array([0.11, 0.08, 0.05])
        radiance = base + np.sin(latitude)[:, None, None] * gradient
        radiance = np.broadcast_to(radiance, (height, width, 3))

        coefficients = diffuse_coefficients(radiance)
        np.testing.assert_allclose(0.2820947918 * coefficients[0], base, atol=1e-6)
        np.testing.assert_allclose(
            0.4886025119 * coefficients[2], (2 / 3) * gradient, atol=2e-6
        )
        np.testing.assert_allclose(coefficients[[1, 3, 4, 5, 7, 8]], 0, atol=1e-6)

    def test_off_axis_sky_pixel_contributes_to_all_nine_harmonics(self):
        height, width = 37, 79
        row, column = 33, 27
        radiance = np.zeros((height, width, 3), dtype="f4")
        radiance[row, column] = [1, 0.25, 3]
        longitude = np.pi * (1 - 2 * (column + 0.5) / width)
        south = np.pi * (row / height - 0.5)
        north = south + np.pi / height
        latitude = (south + north) / 2
        x = np.cos(latitude) * np.cos(longitude)
        y = np.cos(latitude) * np.sin(longitude)
        z = np.sin(latitude)
        basis = np.array([
            0.2820947918,
            0.4886025119 * y, 0.4886025119 * z, 0.4886025119 * x,
            1.092548431 * x * y, 1.092548431 * y * z,
            0.3153915653 * (3 * z * z - 1),
            1.092548431 * x * z, 0.5462742153 * (x * x - y * y),
        ])
        basis[1:4] *= 2 / 3
        basis[4:] /= 4
        area = (np.sin(north) - np.sin(south)) * 2 * np.pi / width
        expected = np.outer(basis * area, radiance[row, column])
        np.testing.assert_allclose(diffuse_coefficients(radiance), expected, rtol=1e-7)

    def test_environment_is_tied_to_the_rendered_altitude_and_sun(self):
        radiance = np.full((*SKY_ENVIRONMENT_SIZE[::-1], 3), 0.125, dtype="f4")
        sun = (0.0, 0.6, 0.8)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(path, radiance, sun, 156.25)
            np.testing.assert_array_equal(
                load_environment(path, sun, 156.25).radiance, radiance
            )
            with self.assertRaisesRegex(ValueError, "sun or eye altitude"):
                load_environment(path, (0.6, 0.0, 0.8), 156.25)
            with self.assertRaisesRegex(ValueError, "sun or eye altitude"):
                load_environment(path, sun, 157.25)

    def test_ground_limb_in_legacy_skies_does_not_project_onto_terrain(self):
        height = 1024
        eye_m = 2622.0
        horizon = -np.arccos(EARTH_RADIUS_KM / (EARTH_RADIUS_KM + eye_m * 0.001))
        elevation = ((np.arange(height) + 0.5) / height - 0.5) * np.pi
        radiance = np.full((height, 2, 3), 0.5, dtype="f4")
        radiance[elevation < horizon] = (0.16, 0.13, 0.11)
        environment = SkyEnvironment(radiance, 1)

        angles = horizon + np.array([-0.005, 0.005])
        directions = np.column_stack((np.cos(angles), np.zeros_like(angles), np.sin(angles)))
        visible = sample_radiance(environment.radiance, directions)
        self.assertGreater(abs(visible[0, 2] - visible[1, 2]), 0.3)
        np.testing.assert_allclose(sample_radiance(terrain_airlight(environment, eye_m), directions), 0.5)
        np.testing.assert_array_equal(sample_radiance(environment.radiance, directions), visible)
        detailed = np.repeat(radiance[:, :1], 360, axis=1)
        detailed[np.flatnonzero(elevation >= horizon)[0], 45, :] = 2
        filtered = terrain_airlight(SkyEnvironment(detailed, 1), eye_m)
        self.assertLess(float(np.ptp(filtered[0, :, 2])), 0.01)

    def test_airlight_is_loaded_separately_from_the_visible_sky(self):
        sky = np.full((*SKY_ENVIRONMENT_SIZE[::-1], 3), 0.125, dtype="f4")
        airlight = sky * 0.5
        sun, eye = (0.0, 0.6, 0.8), 2622.0
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(path, sky, sun, eye, airlight_radiance=airlight)
            environment = load_environment(path, sun, eye)
            np.testing.assert_array_equal(environment.radiance, sky)
            np.testing.assert_array_equal(terrain_airlight(environment, eye), airlight)
            save_environment(path, sky, sun, eye, airlight_radiance=airlight[..., :2])
            with self.assertRaisesRegex(ValueError, "RGB airlight"):
                load_environment(path, sun, eye)

    def test_export_uses_only_the_sky_side_of_the_horizon_for_airlight(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        world = SimpleNamespace(
            submerged=None, clouds=None, aerosol_extinction=0.0,
            frame=SimpleNamespace(datum=0.0), eye=(0, 0, 2622.0), look=(1, 0, 0), sun=(0, 0.6, 0.8),
            celestial=SimpleNamespace(
                sun=SimpleNamespace(angular_radius_rad=0.00465), solar_irradiance_scale=1.0,
            ),
        )
        with context as ctx, patch.object(context, "texture3d", side_effect=AssertionError):
            sky_target = ctx.simple_framebuffer((64, 256), components=4, dtype="f4")
            air_target = ctx.simple_framebuffer(sky_target.size, components=4, dtype="f4")
            atmosphere, sky, *_ = glsl.atmosphere(
                ctx, sky_target, world, (0, 1, 0), (0, 0, 1), environment=True, airlight_target=air_target,
            )

            def blue_below_horizon(target):
                rgb = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4").reshape(256, 64, 3)
                return rgb[[111, 123], 32, 2]

            visible = blue_below_horizon(sky_target)
            airlight = blue_below_horizon(air_target)
            self.assertGreater(abs(float(visible[0] - visible[1])), 0.005)
            np.testing.assert_allclose(airlight, airlight[0], atol=1e-6)
            self.assertGreater(float(airlight[0]), 0.05)
            for resource in (atmosphere, sky, sky_target, air_target):
                resource.release()

    def test_legacy_clear_and_current_hazy_archives_are_distinct(self):
        radiance = np.full((*SKY_ENVIRONMENT_SIZE[::-1], 3), 0.125, dtype="f4")
        sun, eye = (0.0, 0.6, 0.8), 477.25
        haze = aerosol_extinction("haze")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            np.savez(path, radiance=radiance, sun_enu=sun, eye_m=eye)
            np.testing.assert_array_equal(
                load_environment(path, sun, eye).radiance, radiance
            )
            with self.assertRaisesRegex(ValueError, "aerosol extinction"):
                load_environment(path, sun, eye, aerosol=haze)
            save_environment(path, radiance, sun, eye, aerosol=haze)
            np.testing.assert_array_equal(
                load_environment(path, sun, eye, aerosol=haze).radiance, radiance
            )
            with self.assertRaisesRegex(ValueError, "aerosol extinction"):
                load_environment(path, sun, eye)

    def test_mixed_air_columns_cross_the_horizon_and_the_atmosphere_top(self):
        verticals = np.array([-1., -.12, -.01, 0., .15, 1.])
        with np.errstate(invalid="raise", over="raise"):
            for height in (0., 1500., 25000., 110000.):
                batch = column_transmission(height, verticals, .04)
                separate = [direct_sun_transmission(height, v, .04) for v in verticals]
                np.testing.assert_allclose(batch, separate, rtol=1e-13, atol=0.)
                np.testing.assert_array_equal(batch[0], 0.)
                self.assertTrue(np.all((batch >= 0.) & (batch <= 1.)))
            np.testing.assert_array_equal(batch[2:], 1.)
            self.assertTrue(np.all((batch[1] > 0.) & (batch[1] < 1.)))

    def test_solar_transmission_matches_vertical_column_and_varies_with_elevation(self):
        haze = aerosol_extinction("haze")
        clear = np.array(direct_sun_transmission(0.0, 1.0, 0.0))
        rayleigh = 8 * (1 - np.exp(-100 / 8)) * np.array([0.005802, 0.013558, 0.033100])
        ozone = 15 * np.array([0.000650, 0.001881, 0.000085])
        np.testing.assert_allclose(clear, np.exp(-rayleigh - ozone), atol=1e-8)
        zenith = direct_sun_transmission(0.0, 1.0, haze)
        np.testing.assert_allclose(zenith / clear, np.exp(-haze * AEROSOL_HEIGHT_KM))
        low = direct_sun_transmission(0.0, 0.2, haze)
        self.assertTrue(np.all(np.array(low) < zenith))
        self.assertGreater(low[0] / low[2], zenith[0] / zenith[2])
        self.assertTrue(
            np.all(np.array(direct_sun_transmission(1500.0, 1.0, haze)) > zenith)
        )
        self.assertEqual(direct_sun_transmission(0.0, -0.01, 0.0), (0.0, 0.0, 0.0))
        self.assertGreater(direct_sun_transmission(1500.0, -0.01, 0.0)[0], 0.0)
        self.assertEqual(direct_sun_transmission(110_000.0, 1.0, 0.0), (1.0, 1.0, 1.0))

    def test_solar_transmission_matches_the_atmosphere_shader(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")
        with context as ctx:
            fragment = (
                "#version 410 core\n"
                + glsl.shader(glsl.HERE / "medium.glsl")
                + glsl.shader(glsl.HERE / "clear_air.glsl")
                + """
out vec4 colour;
uniform float eyeKm;
uniform float sunVertical;
uniform float aerosol;
void main() {
  Medium air = referenceAir(aerosol);
  vec3 transmission = mediumTransmittanceToTop(air, MediumLook(eyeKm, sunVertical), 2048u);
  colour = vec4(transmission, 1.);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            target = ctx.simple_framebuffer((1, 1), components=4, dtype="f4")
            target.use()
            for eye_m, elevation, haze in (
                (170, 61, 0.0),
                (170, 24, 0.0),
                (170, 8, 0.04),
                (170, 0, 0.04),
                (1500, -0.5, 0.04),
            ):
                with self.subTest(eye_m=eye_m, elevation=elevation, haze=haze):
                    vertical = np.sin(np.radians(elevation))
                    program["eyeKm"].value = 6360 + eye_m * 0.001
                    program["sunVertical"].value = vertical
                    program["aerosol"].value = haze
                    quad.render(vertices=3)
                    gpu = np.frombuffer(
                        target.read(components=3, dtype="f4"), dtype="f4"
                    )
                    np.testing.assert_allclose(
                        direct_sun_transmission(eye_m, vertical, haze),
                        gpu,
                        atol=2e-5,
                        rtol=0,
                    )

    def test_cloudy_camera_disk_adds_the_transmitted_direct_beam(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        sun = (0.0, 0.6, 0.8)
        world = SimpleNamespace(
            exposure_ev=0.0,
            submerged=None,
            aerosol_extinction=0.0,
            frame=SimpleNamespace(datum=0.0),
            eye=(0.0, 0.0, 170.0),
            sun=sun,
            look=sun,
            celestial=SimpleNamespace(
                sun=SimpleNamespace(angular_radius_rad=0.00465),
                solar_irradiance_scale=1.0,
            ),
            clouds=cloud_profile("broken-cloud", 0, 0, (0, 0), 0, 2083),
        )
        with context as ctx, patch.object(context, "texture3d", side_effect=AssertionError):
            target = ctx.simple_framebuffer((1, 1), components=4, dtype="f4")
            archive = glsl.sky_radiance_texture(
                ctx, np.full((2, 4, 3), 0.125, dtype="f4")
            )
            pixels = []
            for transmission in (0.0, 0.27, 1.0):
                air, sky, *_ = glsl.atmosphere(
                    ctx,
                    target,
                    world,
                    (1, 0, 0),
                    (0, -0.8, 0.6),
                    archive=archive,
                    solar_cloud_transmission=transmission,
                )
                air.release()
                sky.release()
                pixels.append(
                    np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
                )
            opaque, partial, transparent = pixels
        np.testing.assert_array_equal(opaque, 0.125)
        self.assertTrue(np.all(transparent > 100))
        np.testing.assert_allclose(partial - opaque, 0.27 * (transparent - opaque))

    def test_solar_beam_integrates_the_limb_above_the_geometric_horizon(self):
        eye_m, radius = 5.338, np.deg2rad(0.2666)
        horizon = solar_disk_transport((0, 1, 0), radius, eye_m, 0.0).horizon
        elevation = np.arcsin(horizon) - np.deg2rad(0.1)
        sun = (0, np.cos(elevation), np.sin(elevation))
        transport = solar_disk_transport(sun, radius, eye_m, 0.0)
        self.assertEqual(direct_sun_transmission(eye_m, sun[2], 0.0), (0, 0, 0))
        actual = np.dot(transport.transmission, (0.2126, 0.7152, 0.0722))
        self.assertAlmostEqual(actual, 0.0127612, delta=0.000015)
        self.assertGreater(transport.beam_direction[2], horizon)
        self.assertAlmostEqual(np.linalg.norm(transport.beam_direction), 1)

        dark = elevation - radius
        self.assertIsNone(
            solar_disk_transport(
                (0, np.cos(dark), np.sin(dark)), radius, eye_m, 0.0
            ).profile
        )

    def test_solar_camera_clips_at_the_observer_horizon(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        eye_m, radius = 5.338, np.deg2rad(0.2666)
        horizon = solar_disk_transport((0, 1, 0), radius, eye_m, 0.0).horizon
        elevation = np.arcsin(horizon) - np.deg2rad(0.1)
        sun = np.array((0, np.cos(elevation), np.sin(elevation)))
        world = SimpleNamespace(
            exposure_ev=0.0,
            submerged=None,
            aerosol_extinction=0.0,
            frame=SimpleNamespace(datum=0.0),
            eye=(0, 0, eye_m),
            sun=sun,
            look=sun,
            celestial=SimpleNamespace(
                sun=SimpleNamespace(angular_radius_rad=radius),
                solar_irradiance_scale=1.0,
            ),
            clouds=None,
        )
        scale = np.tan(1.2 * radius)
        with context as ctx:
            image = ctx.simple_framebuffer((64, 64), components=4, dtype="f4")
            archive = glsl.sky_radiance_texture(ctx, np.zeros((2, 4, 3), dtype="f4"))
            air, sky, *_ = glsl.atmosphere(
                ctx,
                image,
                world,
                (scale, 0, 0),
                (0, -sun[2] * scale, sun[1] * scale),
                archive=archive,
            )
            pixels = np.frombuffer(image.read(components=3, dtype="f4"), dtype="f4")
            disk = pixels.reshape((64, 64, 3))
            np.testing.assert_array_equal(disk[:42], 0)
            self.assertGreater(disk[49, 32, 0], 100)
            np.testing.assert_array_equal(disk[-1], 0)
            for resource in (air, sky, archive, image):
                resource.release()

    def test_glsl_solar_shadow_projection_uses_the_visible_limb(self):
        try:
            from outshine.rendering.glsl import shadow_projection
        except ImportError as error:
            self.skipTest(f"OpenGL reference unavailable: {error}")

        elevation = -np.deg2rad(0.1)
        sun = np.array((0, np.cos(elevation), np.sin(elevation)))
        transport = solar_disk_transport(sun, np.deg2rad(0.2666), 0.0, 0.0)
        world = SimpleNamespace(sun=sun, eye=np.zeros(3), look=np.array((0, 1, 0)))
        projection = shadow_projection(
            world, (100.0, 200.0), 0, direction=transport.beam_direction
        )
        np.testing.assert_allclose(
            projection[:3, :3] @ transport.beam_direction, (0, 0, -0.01), atol=1e-14
        )

    def test_cloud_layer_uses_the_same_highland_surface_sample_for_neighboring_cameras(
        self,
    ):
        sample = {"elevation_m": 3940, "temperature_c": 4.3, "dew_point_c": 4.2}
        for longitude, latitude in (
            (-79.22314363, -2.78295442),
            (-79.22244778, -2.7827814),
        ):
            args = ("overcast", longitude, latitude, (0, 0), 0, 2083)
            default = cloud_profile(*args)
            weather = cloud_profile(*args, surface_weather=sample)
            self.assertEqual(default.layer[:2], (0.90, 1.36))
            np.testing.assert_allclose(weather.layer[:2], (3.9525, 4.4125))
            self.assertEqual(default.layer[2:], weather.layer[2:])
            self.assertNotEqual(default.archive_key, weather.archive_key)
        with self.assertRaisesRegex(ValueError, "dew point"):
            cloud_profile(*args, surface_weather=sample | {"dew_point_c": 5})

    def test_lunar_sky_scales_the_same_atmosphere_and_cloud_transport(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        light = (0.0, 0.6, 0.8)
        world = SimpleNamespace(
            exposure_ev=0.0,
            submerged=None,
            aerosol_extinction=0.04,
            frame=SimpleNamespace(datum=0.0),
            eye=(0.0, 0.0, 170.0),
            sun=light,
            look=light,
            celestial=SimpleNamespace(
                sun=SimpleNamespace(angular_radius_rad=0.00465),
                moon=SimpleNamespace(direction=light),
                solar_irradiance_scale=1.0,
            ),
        )
        fraction = 2.5e-6
        with context as ctx:
            target = ctx.simple_framebuffer((64, 32), components=4, dtype="f4")
            for clouds in (None, cloud_profile("overcast", 0, 0, (0, 0), 0, 2083)):
                world.clouds = clouds
                frames = []
                for solar_scale, lunar_flux in ((1.0, 0.0), (0.0, 2.5 * fraction)):
                    world.celestial.solar_irradiance_scale = solar_scale
                    air, sky, _, _, _, lunar = glsl.atmosphere(
                        ctx,
                        target,
                        world,
                        (1, 0, 0),
                        (0, -0.8, 0.6),
                        environment=True,
                        lunar_flux=lunar_flux,
                    )
                    frames.append(
                        np.frombuffer(
                            target.read(components=4, dtype="f4"), dtype="f4"
                        ).reshape(-1, 4)
                    )
                    air.release()
                    sky.release()
                    if lunar is not None:
                        lunar.release()
                solar, lunar = frames
                self.assertGreater(solar[:, :3].max(), 0.01)
                np.testing.assert_allclose(lunar[:, :3], fraction * solar[:, :3])
                np.testing.assert_array_equal(lunar[:, 3], solar[:, 3])

    def test_planet_shadow_blocks_night_radiance_including_downward_rays(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        def direction(elevation):
            angle = np.deg2rad(elevation)
            return (np.cos(angle), 0, np.sin(angle))

        body = SimpleNamespace(
            sun=SimpleNamespace(angular_radius_rad=0.00465),
            moon=SimpleNamespace(),
            solar_irradiance_scale=1.0,
        )
        world = SimpleNamespace(
            exposure_ev=0.0,
            submerged=None,
            aerosol_extinction=0.0,
            frame=SimpleNamespace(datum=0.0),
            eye=(0.0, 0.0, 5.338),
            look=(1.0, 0.0, 0.0),
            celestial=body,
        )
        with context as ctx:
            target = ctx.simple_framebuffer((192, 256), components=4, dtype="f4")
            for clouds in (None, cloud_profile("overcast", 0, 0, (0, 0), 0, 2083)):
                world.clouds = clouds
                peaks = []
                for sun, moon in ((-74, -77), (-6, -77), (45, -77), (-74, 38)):
                    world.sun = direction(sun)
                    body.moon.direction = direction(moon)
                    air, sky, _, _, _, lunar = glsl.atmosphere(
                        ctx,
                        target,
                        world,
                        (0, 1, 0),
                        (0, 0, 1),
                        environment=True,
                        lunar_flux=4e-6,
                    )
                    peaks.append(
                        np.frombuffer(
                            target.read(components=3, dtype="f4"), dtype="f4"
                        ).max()
                    )
                    for resource in (air, sky, lunar):
                        resource.release()
                night, twilight, daylight, moonlit = peaks
                self.assertEqual(night, 0)
                self.assertGreater(twilight, 1e-5)
                self.assertLess(twilight, 0.03 * daylight)
                self.assertGreater(moonlit, 1e-8)

            # At a high station a source slightly below the local horizontal
            # still clears the Earth and a low cloud deck.
            world.eye = (0.0, 0.0, 3939.0)
            for elevation, expected in ((-1, 1.0), (-3, 0.0)):
                world.sun = direction(elevation)
                air, sky, transmission, *_ = glsl.atmosphere(
                    ctx, target, world, (0, 1, 0), (0, 0, 1), environment=True
                )
                self.assertEqual(transmission, expected)
                air.release()
                sky.release()

    def test_cloud_sky_keeps_its_advected_field_and_direct_light(self):
        def profile(name, elapsed):
            return cloud_profile(name, 16.22, 48.24, (0, 0), elapsed, 2083)

        broken = profile("broken-cloud", 0)
        later = profile("broken-cloud", 90)
        np.testing.assert_allclose(
            np.array(later.origin_km) - broken.origin_km, -90 * WIND_KM_S
        )
        np.testing.assert_array_equal(
            broken.sun_map_origin([5, 10, 2], 300), [5, 10, 2]
        )
        np.testing.assert_array_equal(
            broken.sun_map_origin([5, 10, 2900], 300), [5, 10, 900]
        )
        self.assertIsNone(profile("clear", 0))
        sun, eye = (0.0, 0.6, 0.8), 477.25
        radiance = np.full((*CLOUD_ENVIRONMENT_SIZE[::-1], 3), 0.125, dtype="f4")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(path, radiance, sun, eye, clouds=broken, cloud_sun=0.37)
            restored = load_environment(path, sun, eye, clouds=broken)
            self.assertEqual(restored.cloud_sun, 0.37)
            self.assertIsNone(restored.cloud_sun_map)
            np.testing.assert_array_equal(restored.radiance, radiance)
            for mismatch in (None, later, profile("overcast", 0)):
                with self.assertRaisesRegex(ValueError, "cloud recipe"):
                    load_environment(path, sun, eye, clouds=mismatch)
            save_environment(path, radiance, sun, eye, clouds=broken, cloud_sun=np.nan)
            with self.assertRaisesRegex(ValueError, "solar transmission"):
                load_environment(path, sun, eye, clouds=broken)

    def test_cloud_sun_map_round_trips_and_checks_transmission(self):
        clouds = cloud_profile("broken-cloud", 16.22, 48.24, (0, 0), 0, 2083)
        sun, eye = (0.0, 0.6, 0.8), 477.25
        radiance = np.full((*CLOUD_ENVIRONMENT_SIZE[::-1], 3), 0.125, dtype="f4")
        transmission = np.full((SUN_MAP_SIZE, SUN_MAP_SIZE), 0.8, dtype="f4")
        transmission[: SUN_MAP_SIZE // 2] = 0.2
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(
                path, radiance, sun, eye, clouds=clouds, cloud_sun_map=transmission
            )
            restored = load_environment(path, sun, eye, clouds=clouds)
            np.testing.assert_array_equal(restored.cloud_sun_map, transmission)

            transmission[0, 0] = 1.2
            save_environment(
                path, radiance, sun, eye, clouds=clouds, cloud_sun_map=transmission
            )
            with self.assertRaisesRegex(ValueError, "solar transmission map"):
                load_environment(path, sun, eye, clouds=clouds)

    def test_cloud_export_leaves_the_resident_context_ready_to_draw(self):
        from outshine.rendering import glsl
        from outshine.rendering.image import gl_context

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")
        world = SimpleNamespace(
            submerged=None, aerosol_extinction=0., frame=SimpleNamespace(datum=0.),
            eye=(0., 0., 170.), look=np.array([0., 1., 0.]), focal=600., sun=(0., .6, .8),
            celestial=SimpleNamespace(
                sun=SimpleNamespace(angular_radius_rad=.00465), solar_irradiance_scale=1.,
                moon=SimpleNamespace(direction=(0., -.6, -.8), distance_au=.00257),
                lunar_illuminated_fraction=0.,
            ),
            weather="broken-cloud", clouds=cloud_profile("broken-cloud", 0, 0, (0, 0), 0, 2083),
        )
        with (
            context as ctx, tempfile.TemporaryDirectory() as directory,
            patch.object(glsl, "CLOUD_ENVIRONMENT_SIZE", (32, 16)),
            patch.object(glsl, "SKY_ENVIRONMENT_SIZE", (32, 16)),
            patch.object(glsl, "SUN_MAP_SIZE", 16),
            patch.object(glsl, "cloud_noise", return_value=np.full((8, 8, 8, 3), .2, "f4")),
            patch("builtins.print"),
        ):
            scene = ctx.simple_framebuffer((2, 2))
            scene.use()
            glsl.export_sky(ctx, world, {"id": "cloud"}, Path(directory))
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            self.assertIs(ctx.fbo, scene)
            source = glsl.sky_radiance_texture(ctx, np.full((2, 4, 3), .5, "f4"))
            atlas = glsl.sky_specular_atlas(ctx, source)
            self.assertIs(ctx.fbo, scene)
            w, h = atlas.size
            pixels = np.frombuffer(atlas.read(), "f2").reshape(h, w, 4)
            brdf = pixels[-w:, :, :2]
            self.assertTrue(np.isfinite(brdf).all())
            self.assertGreater(np.ptp(brdf), 0.5)
            np.testing.assert_array_equal(brdf[[0, -1]], brdf[[1, -2]])
            np.testing.assert_array_equal(brdf[:, [0, -1]], brdf[:, [1, -2]])
            scene.clear(red=1.)
            self.assertEqual(scene.read(components=3), bytes([255, 0, 0]) * 4)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            for obj in (atlas, source, scene):
                obj.release()

    def test_direct_cloud_probe_keeps_attenuation_above_the_receiver_per_band(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        with context as ctx:
            fragment = (
                "#version 410 core\n"
                + glsl.shader(glsl.HERE / "medium.glsl")
                + glsl.shader(glsl.HERE / "clear_air.glsl")
                + glsl.shader(glsl.HERE / "reference_cloud.glsl")
                + """
out vec4 colour;
const float heights[4] = float[4](.2, 2., 5., 7.);
void main() {
  Medium air = referenceAir(0.);
  float radius = air.BottomRadiusKm + heights[int(gl_FragCoord.x)];
  colour = vec4(cloudSunBands(air, radius, vec3(0., 0., 1.), vec2(0.), 32), 1.);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            program["cloudKind"].value = 3
            layers = np.array(
                ((1, 1.5, 0.4, 2), (3, 4, 0.4, 1), (6, 6.8, 0.4, 0.5)), dtype="f4"
            )
            program["cloudLayers"].write(layers.tobytes())
            program["cloudOvercastMix"].value = (1, 1, 1)
            noise = ctx.texture3d(
                (1, 1, 1),
                3,
                np.array((0.75, 0.5, 0.5), dtype="f4").tobytes(),
                dtype="f4",
            )
            noise.use(0)
            target = ctx.simple_framebuffer((4, 1), components=4, dtype="f4")
            target.use()
            quad = ctx.vertex_array(program, [])
            quad.render(vertices=3)
            values = np.frombuffer(
                target.read(components=3, dtype="f4"), dtype="f4"
            ).reshape(4, 3)
            # Smoothstep profiles integrate to 0.70 across each band.
            below = np.exp(-0.96 * 0.70 * (layers[:, 1] - layers[:, 0]) * layers[:, 3])
            expected = np.where(np.arange(4)[:, None] <= np.arange(3), below, 1)
            np.testing.assert_allclose(values, expected, atol=0.0015, rtol=0)
            for resource in (quad, target, noise, program):
                resource.release()

    def test_layered_cloud_archive_requires_one_spatial_channel_per_band(self):
        clouds = CloudProfile(
            3,
            tuple(CloudBand(height, height + 0.5, 0.4, 2, 0.5) for height in (1, 3, 6)),
            (0, 0),
            2083,
        )
        sun = (0, 0, 1)
        radiance = np.zeros((*CLOUD_ENVIRONMENT_SIZE[::-1], 3), dtype="f4")
        transmission = np.empty((SUN_MAP_SIZE, SUN_MAP_SIZE, 3), dtype="f4")
        transmission[:] = (0.5, 0.6, 0.8)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(
                path, radiance, sun, 100, clouds=clouds, cloud_sun_map=transmission
            )
            restored = load_environment(path, sun, 100, clouds=clouds)
            np.testing.assert_array_equal(restored.cloud_sun_map, transmission)
            save_environment(
                path,
                radiance,
                sun,
                100,
                clouds=clouds,
                cloud_sun_map=transmission[..., 0],
            )
            with self.assertRaisesRegex(ValueError, "solar transmission map"):
                load_environment(path, sun, 100, clouds=clouds)

    def test_lunar_cloud_transmission_is_bound_to_the_archived_direction(self):
        clouds = cloud_profile("broken-cloud", 16.22, 48.24, (0, 0), 0, 2083)
        sun, moon, eye = (0.0, -0.6, -0.8), (0.0, 0.6, 0.8), 477.25
        radiance = np.zeros((*CLOUD_ENVIRONMENT_SIZE[::-1], 3), dtype="f4")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(path, radiance, sun, eye, clouds=clouds)
            self.assertEqual(
                load_environment(path, sun, eye, clouds=clouds).cloud_moon, 0
            )
            save_environment(
                path, radiance, sun, eye, clouds=clouds, moon=moon, cloud_moon=0.17
            )
            archive = load_environment(path, sun, eye, clouds=clouds, moon=moon)
            self.assertEqual(archive.cloud_moon, 0.17)
            self.assertIsNone(archive.lunar_irradiance)
            with self.assertRaisesRegex(ValueError, "sky moon differs"):
                load_environment(path, sun, eye, clouds=clouds, moon=(0.0, 0.8, 0.6))
            save_environment(
                path,
                radiance,
                sun,
                eye,
                clouds=clouds,
                moon=moon,
                lunar_irradiance=6e-6,
            )
            self.assertEqual(
                load_environment(path, sun, eye, clouds=clouds).lunar_irradiance, 6e-6
            )
            with self.assertRaisesRegex(ValueError, "lunar sky irradiance differs"):
                load_environment(
                    path, sun, eye, clouds=clouds, moon=moon, lunar_irradiance=5e-7
                )

    def test_first_revision_cloud_radiance_replays_at_the_original_field(self):
        sun, eye = (0.0, 0.6, 0.8), 477.25
        clouds = cloud_profile("broken-cloud", 16.22, 48.24, (0, 0), 0, 2083)
        old_key = (1, *clouds.archive_key[1:])
        radiance = np.full((*CLOUD_ENVIRONMENT_SIZE[::-1], 3), 0.125, dtype="f4")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            for key in (old_key, (0, *old_key[1:]), (*old_key[:-1], old_key[-1] + 1)):
                np.savez(
                    path,
                    radiance=radiance,
                    sun_enu=sun,
                    eye_m=eye,
                    clouds=key,
                    cloud_sun=0.37,
                )
                if key == old_key:
                    restored = load_environment(path, sun, eye, clouds=clouds)
                    np.testing.assert_array_equal(restored.radiance, radiance)
                    self.assertEqual(restored.cloud_sun, 0.37)
                else:
                    with self.assertRaisesRegex(ValueError, "cloud recipe"):
                        load_environment(path, sun, eye, clouds=clouds)

    def test_angular_cloud_transmission_round_trips_with_the_sky(self):
        clouds = cloud_profile("overcast", 16.22, 48.24, (0, 0), 0, 2083)
        sun, eye = (0.0, -0.6, -0.8), 477.25
        radiance = np.zeros((*CLOUD_ENVIRONMENT_SIZE[::-1], 3), dtype="f4")
        transmission = np.ones((*CLOUD_ENVIRONMENT_SIZE[::-1], 1), dtype="f4")
        transmission[:40] = 0.13
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sky.npz"
            save_environment(
                path, radiance, sun, eye, clouds=clouds, cloud_transmission=transmission
            )
            archive = load_environment(path, sun, eye, clouds=clouds)
            np.testing.assert_array_equal(archive.cloud_transmission, transmission)
            transmission[0, 0] = np.nan
            save_environment(
                path, radiance, sun, eye, clouds=clouds, cloud_transmission=transmission
            )
            with self.assertRaisesRegex(ValueError, "angular cloud transmission"):
                load_environment(path, sun, eye, clouds=clouds)


if __name__ == "__main__":
    unittest.main()
