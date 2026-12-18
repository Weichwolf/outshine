from unittest import TestCase

import numpy as np
from outshine.water.optics import WaterOptics, optics_profiles, water_path_terms


class WaterPathTest(TestCase):
    def test_colour_planes_match_each_ray_with_a_shared_eye_depth(self):
        optics = WaterOptics((.21, .30, .40), (.1, .1, .1), (.21, .45, .09))
        for dtype in (np.float32, np.float64):
            length = np.linspace(0, 6, 16389, dtype=dtype)
            target = np.linspace(6, 0, len(length), dtype=dtype)
            # Exercise the integral limit on surface paths and the first
            # samples outside it, with unequal coefficients across RGB.
            length[:4] = (0, 1e-7, 2e-4, 5e-4)
            target[:4] = (0, 1e-7, 1e-4, 0)
            for origin in (0, 3.5):
                expected = water_path_terms(length, np.full(len(length), origin), target, optics)
                actual = water_path_terms(length, origin, target, optics)
                for a, b in zip(actual, expected, strict=True):
                    np.testing.assert_array_equal(a, b, strict=True)

    def test_view_beam_and_diffuse_depth_have_independent_coefficients(self):
        optics = optics_profiles(
            [
                {
                    "water_class": "lake",
                    "source_id": "field",
                    "beam_extinction_rgb_m_inv": [0.43, 0.28, 0.32],
                    "downwelling_rgb_m_inv": [0.37, 0.14, 0.15],
                }
            ]
        )[("lake", "field")]
        view, light, veil = water_path_terms(
            [3.0, 0.0], [12.0, 0.0], [13.0, 0.0], optics
        )
        np.testing.assert_allclose(view[0], np.exp(-3 * np.array([0.43, 0.28, 0.32])))
        np.testing.assert_allclose(light[0], np.exp(-13 * np.array([0.37, 0.14, 0.15])))
        np.testing.assert_array_equal(view[1], np.ones(3))
        np.testing.assert_array_equal(veil[1], np.zeros(3))
        _, _, shallow = water_path_terms(3.0, 0.0, 1.0, optics)
        self.assertTrue((veil[0] < shallow).all())

    def test_integral_matches_quadrature_for_level_rising_and_descending_paths(self):
        beam = np.array([0.21, 0.30, 0.40])
        diffuse = np.array([0.21, 0.45, 0.09])
        optics = WaterOptics(tuple(beam), (0.1, 0.1, 0.1), tuple(diffuse))
        fraction = np.linspace(0.0, 1.0, 8193)[:, None]
        for length, origin, target in (
            (2.0, 3.0, 3.0),
            (2.0, 2.0, 0.0),
            (4.0, 0.0, 3.0),
        ):
            with self.subTest(length=length, origin=origin, target=target):
                tau = length * beam
                depth = origin + fraction * (target - origin)
                expected = np.trapezoid(
                    tau * np.exp(-tau * fraction - depth * diffuse),
                    fraction[:, 0],
                    axis=0,
                )
                _, _, actual = water_path_terms(length, origin, target, optics)
                np.testing.assert_allclose(actual, expected, rtol=3e-8, atol=1e-12)
