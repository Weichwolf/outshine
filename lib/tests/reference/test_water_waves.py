"""Verify the shared analytic ripple parameters before the renderer adapters."""

import unittest
from math import tau

import numpy as np
from outshine.materials.detail_coordinates import METRES_PER_DEGREE, DetailFrame
from outshine.water.caustics import (
    SIDE_TEXELS,
    TEXEL_M,
    ripple_gradient,
    sees_caustic_depth,
    splat_rays,
    water_caustics,
)
from outshine.water.optics import DEFAULT_OPTICS, SubmergedView
from outshine.water.waves import (
    FILTER_END,
    FILTER_START,
    WAVELENGTHS_M,
    filter_water_sky,
    water_waves,
)


class WaterWaveTest(unittest.TestCase):
    seconds = 1687773600.0

    def test_caustic_ray_footprint_keeps_only_weights_inside_the_grid(self):
        positions = np.array([[-0.25, 0.5], [1.25, 0], [0.5, 1.25]])
        np.testing.assert_array_equal(splat_rays(positions, 2), [[0.375, 0.75], [0.75, 0.375]])

    def test_padded_ray_bins_match_ordered_corner_sums_at_every_border(self):
        side = 17
        points = np.random.default_rng(19).uniform(-4., side + 4., (8192, 2))
        points[:4] = [[-1, 0], [side, side], [0, 0], [side - .5, side - .5]]
        expected = np.zeros((side, side))
        x, y = np.floor(points).astype(int).T
        u, v = points.T - (x, y)
        for row, wy in ((y, 1 - v), (y + 1, v)):
            for column, wx in ((x, 1 - u), (x + 1, u)):
                valid = (row >= 0) & (row < side) & (column >= 0) & (column < side)
                layer = np.zeros_like(expected)
                np.add.at(layer, (row[valid], column[valid]), (wx * wy)[valid])
                expected += layer
        np.testing.assert_array_equal(splat_rays(points, side), expected)
        np.testing.assert_array_equal(splat_rays(points[:0], side), np.zeros_like(expected))

    def test_lattice_slope_matches_the_direct_surface_evaluation(self):
        axis = np.arange(-2, 3)
        origin = np.array([0.28, 3.91])
        texel = np.array([0.91, 1.05]) * TEXEL_M
        frame = DetailFrame(np.zeros(3), np.ones(3))
        waves = water_waves(frame, self.seconds, 2083, "clear")
        rays = np.column_stack([grid.ravel() for grid in np.meshgrid(axis, axis)])
        points = origin + (rays + 0.5) * texel
        vectors = waves[:, :2]
        direct = (np.cos(points @ vectors.T + waves[:, 2]) * waves[:, 3]) @ vectors
        np.testing.assert_allclose(
            ripple_gradient(axis, origin, texel, waves), direct, atol=1e-12
        )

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
        offset = 60
        moved = DetailFrame(origin + [offset * TEXEL_M, 0, 0], frame.scale)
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
        shifted = b.layers()[5, 40:-40, 100 - offset : -40 - offset].astype(float)
        self.assertAlmostEqual(first.mean(), 1, delta=0.015)
        self.assertGreater(float(np.percentile(first, 95)), 1.20)
        self.assertGreater(first.min(), 0)
        np.testing.assert_allclose(first, shifted, atol=0.0001, rtol=0.001)
        width = round(4.8 / TEXEL_M)
        start = (size - width) // 2
        patch = depths[5, start : start + width, start : start + width].astype(float)
        taper = np.hanning(width)
        power = np.abs(np.fft.rfft2((patch - patch.mean()) * taper[:, None] * taper))**2
        self.assertLess(power.max() / power.sum(), 0.03)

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

    def test_pixel_filter_keeps_multiple_ripple_modes_at_grazing_angles(self):
        frame = DetailFrame(np.zeros(3), np.ones(3))
        footprints = np.array((0.15, 0.22, 0.26))[:, None]
        for bearing in range(0, 360, 30):
            with self.subTest(bearing=bearing):
                waves = water_waves(
                    frame, self.seconds, 2083, "clear", {"towards_deg": bearing}
                )
                frequency = np.linalg.norm(waves[:, :2], axis=1)
                pixel_phase = frequency * footprints
                fade = np.clip(
                    (pixel_phase - FILTER_START) / (FILTER_END - FILTER_START),
                    0,
                    1,
                )
                strength = 1 - fade**2 * (3 - 2 * fade)
                variance = (frequency * waves[:, 3] * strength) ** 2
                dominant_share = variance.max(axis=1) / variance.sum(axis=1)
                self.assertLess(dominant_share.max(), 0.55)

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
