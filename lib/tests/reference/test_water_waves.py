"""Verify the shared analytic ripple parameters before the renderer adapters."""

import unittest
from math import tau

import numpy as np
from outshine.materials.detail_coordinates import METRES_PER_DEGREE, DetailFrame
from outshine.water.waves import WAVELENGTHS_M, filter_water_sky, water_waves


class WaterWaveTest(unittest.TestCase):
    seconds = 1687773600.0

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
        earlier = water_waves(frame, self.seconds, 2083, "clear")
        later = water_waves(frame, self.seconds + 0.65, 2083, "clear")
        np.testing.assert_array_equal(earlier[:, [0, 1, 3]], later[:, [0, 1, 3]])
        expected = np.exp(-0.65j * np.sqrt(9.81 * tau / WAVELENGTHS_M))
        np.testing.assert_allclose(
            np.exp(1j * (later[:, 2] - earlier[:, 2])), expected, atol=5e-6
        )
        calm = water_waves(frame, self.seconds, 2083, "clear", {"speed_m_s": 0})
        np.testing.assert_array_equal(calm[:, 3], 0)

    def test_observed_wind_changes_amplitudes_at_fixed_phases(self):
        frame = DetailFrame(np.array([1_700_000, 8_600_000, 0]), np.ones(3))
        east = water_waves(frame, self.seconds, 2083, "clear", observed_wind=(2.1, 0))
        north = water_waves(frame, self.seconds, 2083, "clear", observed_wind=(0, 2.1))
        np.testing.assert_array_equal(east[:, :3], north[:, :3])
        self.assertFalse(np.allclose(east[:, 3], north[:, 3]))
        slope = np.linalg.norm(east[:, :2] * east[:, 3, None])
        self.assertAlmostEqual(slope, np.linalg.norm(north[:, :2] * north[:, 3, None]))
        calm = water_waves(frame, self.seconds, 2083, "clear", observed_wind=(0, 0))
        np.testing.assert_array_equal(calm[:, 3], 0)
        explicit = {"speed_m_s": 1.7, "towards_deg": 15}
        np.testing.assert_array_equal(
            water_waves(frame, self.seconds, 2083, "clear", explicit),
            water_waves(
                frame, self.seconds, 2083, "clear", explicit, observed_wind=(2.1, 0)
            ),
        )

    def test_unresolved_waves_spread_the_grazing_reflection_in_elevation(self):
        frame = DetailFrame(np.zeros(3), np.ones(3))
        waves = water_waves(frame, self.seconds, 2083, "clear", observed_wind=(2.1, 0))
        sky = np.zeros((128, 256, 3), dtype="f4")
        sky[64, 128] = (1, 2, 4)
        softened = filter_water_sky(sky, waves)
        self.assertLess(softened[64, 128, 0], 0.5)
        self.assertGreater(softened[66, 128, 0], softened[64, 130, 0] * 10)
        self.assertTrue(np.isfinite(softened).all())
        self.assertGreaterEqual(softened.min(), 0)
        uniform = np.full_like(sky, 0.4)
        np.testing.assert_allclose(filter_water_sky(uniform, waves), uniform, rtol=1e-6)
        waves[:, 3] = 0
        self.assertIs(filter_water_sky(sky, waves), sky)
