"""Verify the shared analytic ripple parameters before the renderer adapters."""

import unittest
from math import tau

import numpy as np
from outshine.materials.detail_coordinates import METRES_PER_DEGREE, DetailFrame
from outshine.water.caustics import (
    SIDE_TEXELS,
    sees_caustic_depth,
    splat_rays,
    water_caustics,
)
from outshine.water.optics import DEFAULT_OPTICS, SubmergedView
from outshine.water.waves import WAVELENGTHS_M, water_waves


class WaterWaveTest(unittest.TestCase):
    seconds = 1687773600.0

    def test_caustic_ray_footprint_keeps_only_weights_inside_the_grid(self):
        positions = np.array([[-0.25, 0.5], [1.25, 0], [0.5, 1.25]])
        np.testing.assert_array_equal(splat_rays(positions, 2), [[0.375, 0.75], [0.75, 0.375]])

    def test_deep_camera_bakes_caustics_when_it_can_see_shallower_surface_points(self):
        deep = SubmergedView(13.4, DEFAULT_OPTICS)
        self.assertFalse(sees_caustic_depth(deep, (0, 0, -1), 700))
        self.assertTrue(sees_caustic_depth(deep, (1, 0, 0), 700))
        self.assertTrue(sees_caustic_depth(deep, (0, 0, 1), 700))
        self.assertTrue(sees_caustic_depth(SubmergedView(1.0, DEFAULT_OPTICS), (0, 0, -1), 700))

    def test_recentered_tiles_read_the_same_phase(self):
        world_xy = np.array([1837425.0, 5356837.6])
        frames = (
            DetailFrame(np.r_[world_xy - [84, 22], 150], np.array([1.48, 1, 1])),
            DetailFrame(np.r_[world_xy + [112, 47], 160], np.array([1.49, 1.002, 1])),
        )
        phases = []
        for frame in frames:
            waves = water_waves(frame, self.seconds, 2083, "clear")
            local = (world_xy - frame.origin[:2]) / frame.scale[:2]
            phases.append(waves[:, :2] @ local + waves[:, 2])
        np.testing.assert_allclose(np.cos(phases[0]), np.cos(phases[1]), atol=1e-6)
        gpu_phase = [np.cos(phase.astype("f4")) for phase in phases]
        np.testing.assert_allclose(gpu_phase[0], gpu_phase[1], atol=4e-4)

    def test_antimeridian_does_not_reset_wave_phase(self):
        y = 48 * METRES_PER_DEGREE[1]
        left = DetailFrame(np.array([-180 * METRES_PER_DEGREE[0], y, 0]), np.ones(3))
        right = DetailFrame(np.array([180 * METRES_PER_DEGREE[0], y, 0]), np.ones(3))
        a = water_waves(left, self.seconds, 2083, "clear")
        b = water_waves(right, self.seconds, 2083, "clear")
        np.testing.assert_allclose(np.cos(a[:, 2]), np.cos(b[:, 2]), atol=1e-5)

    def test_time_advances_phase_and_calm_wind_leaves_the_surface_flat(self):
        frame = DetailFrame(np.zeros(3), np.ones(3))
        elapsed = 0.625
        earlier = water_waves(frame, self.seconds, 2083, "clear")
        later = water_waves(frame, self.seconds + elapsed, 2083, "clear")
        np.testing.assert_array_equal(earlier[:, [0, 1, 3]], later[:, [0, 1, 3]])
        expected = np.exp(-elapsed * 1j * np.sqrt(9.81 * tau / WAVELENGTHS_M))
        short = WAVELENGTHS_M < 0.2
        k = tau / WAVELENGTHS_M[short]
        expected[short] = np.exp(-elapsed * 1j * np.sqrt(9.81 * k + 7.28e-5 * k**3))
        np.testing.assert_allclose(
            np.exp(1j * (later[:, 2] - earlier[:, 2])), expected, atol=1e-5
        )
        calm = water_waves(frame, self.seconds, 2083, "clear", {"speed_m_s": 0})
        np.testing.assert_array_equal(calm[:, 3], 0)

    def test_caustic_irradiance_redistributes_the_beam_and_follows_world_phase(self):
        origin = np.array([1837425.0, 5356837.6, 150.0])
        frame = DetailFrame(origin, np.ones(3))
        moved = DetailFrame(origin + [1.0, 0, 0], frame.scale)
        sun = np.array([0.0, 0.6, 0.8])
        centre = np.array([0.001, 0.001])
        waves = water_waves(frame, self.seconds, 2083, "clear")
        calm = waves.copy()
        calm[:, 3] = 0
        self.assertIsNone(water_caustics(centre, frame, calm, sun, 0.00465))
        self.assertIsNone(water_caustics(centre, frame, waves, [0, 1, 0], 0.00465))
        a = water_caustics(centre, frame, waves, sun, 0.00465)
        b = water_caustics(
            centre, moved, water_waves(moved, self.seconds, 2083, "clear"), sun, 0.00465
        )
        size = SIDE_TEXELS
        depths = a.layers()
        self.assertTrue((depths[0] == 1).all())
        np.testing.assert_array_equal(depths[5], a.pixels[size : 2 * size, size : 2 * size])
        first = depths[5, 40:-40, 100:-40].astype(float)
        shifted = b.layers()[5, 40:-40, 50:-90].astype(float)
        self.assertAlmostEqual(first.mean(), 1, delta=0.015)
        self.assertGreater(float(np.percentile(first, 95)), 1.20)
        self.assertGreater(first.min(), 0)
        np.testing.assert_allclose(first, shifted, atol=0.001)
