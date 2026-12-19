"""Replay crown irradiance in local and Earth-centred metric frames."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.image import gl_context
from outshine.vegetation.canopy_light import CanopyLight, canopy_depth_kernel


class CanopyComputeTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering.canopy_compute import canopy_compute
        except ImportError as error:
            self.skipTest(f"GLSL unavailable: {error}")
        self.compute = canopy_compute

    def context(self):
        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - platform-specific glcontext errors
            self.skipTest(f"GLSL unavailable: {error}")
        self.addCleanup(ctx.release)
        from outshine.rendering.canopy_compute import supports_compute

        if not supports_compute(ctx):
            self.skipTest("OpenGL compute unavailable")
        return ctx

    def test_legacy_context_keeps_cpu_path(self):
        with self.compute(SimpleNamespace(version_code=410)):
            self.assertIsNone(canopy_depth_kernel.get())

    def test_stands_stay_resident_across_reordered_receiver_batches(self):
        ctx = self.context()
        rng = np.random.default_rng(415)
        roots = rng.uniform(-80, 80, (1271, 2))
        crowns = [
            (roots, 3., rng.uniform(.1, 11., len(roots)), 1.8),
            (roots[:3], 2., 12., .5),
        ]
        xy = rng.uniform(-95, 95, (4103, 2))
        xy[:10] = roots[:10]
        xy[-2:] = [[-1e6, 0.], [1e6, 1e6]]
        frame = SimpleNamespace(lon=179.9999, lat=-44., metres=np.array([80000., 111000.]))
        for local in (None, frame):
            expected = CanopyLight(crowns, frame=local)(xy)
            with self.compute(ctx), patch("outshine.vegetation.canopy_light.cKDTree", side_effect=AssertionError):
                light = CanopyLight(crowns, frame=local)
                np.testing.assert_allclose(light(xy), expected, rtol=1e-12, atol=1e-14)
                with patch("outshine.rendering.canopy_compute._grid", side_effect=AssertionError):
                    np.testing.assert_allclose(light(xy[::-1]), expected[::-1], rtol=1e-12, atol=1e-14)
            self.assertIsNone(canopy_depth_kernel.get())

    def test_kernel_edges_cache_revision_and_sparse_fallback(self):
        ctx = self.context()
        roots = np.array([[0., 0.], [48., 0.], [48., 0.]])
        crowns = [(roots, 3., 8., 1.8)]
        xy = np.array([[x, 0.] for x in (0., 8., 20., 21., 23., 24., 25., 28., 48., 73.)])
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            expected = CanopyLight(crowns, cache=cache)(xy)
            with self.compute(ctx):
                light = CanopyLight(crowns, cache=cache)
                np.testing.assert_allclose(light(xy), expected, rtol=1e-14)
                self.assertEqual(len(list(cache.glob("light-*.npz"))), 2)
                sparse = CanopyLight([(np.array([[0., 0.], [1e6, 1e6]]), 3., 8., 1.8)])
                actual = sparse(xy)
            np.testing.assert_array_equal(actual, sparse(xy))
