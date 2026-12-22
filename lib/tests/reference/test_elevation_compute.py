"""Offscreen DEM interpolation must preserve the full CPU sample contract."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.image import gl_context
from outshine.sources.elevation import Elevation, terrarium_kernel


class ElevationComputeTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering.elevation_compute import elevation_compute
        except ImportError as error:
            self.skipTest(f"GLSL unavailable: {error}")
        self.compute = elevation_compute

    def context(self):
        from outshine.rendering.compute import supports_compute

        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL unavailable: {error}")
        self.addCleanup(ctx.release)
        if not supports_compute(ctx):
            self.skipTest("GLSL compute unavailable")
        return ctx

    def test_legacy_context_retains_cpu(self):
        with self.compute(SimpleNamespace(version_code=410)):
            self.assertIsNone(terrarium_kernel.get())

    def test_packed_cardinal_probes_match_cpu_across_levels_and_boundaries(self):
        from outshine.terrain.site import DEMHeights, sample_site

        ctx = self.context()
        dem = Elevation([])
        rng = np.random.default_rng(143)
        for tile in ((1, 0, 0), (1, 0, 1), (1, 1, 0), (0, 0, 0)):
            heights = rng.integers(-100000, 600000, (33, 57)).astype(float) / 256
            heights.flags.writeable = False
            dem.receipts[tile] = {}
            dem._rasters[tile] = heights

        # Repeated rows, an irregular tail and a partial second dispatch.
        lat = np.repeat(np.linspace(-4., 4., 257), 211)
        lon = rng.uniform(-5., 5., len(lat))
        lat[-221:] = rng.uniform(-4., 4., 221)
        for distance in (None, 380.):
            expected = sample_site(DEMHeights(dem), lat, lon, 7., landform_m=distance)
            with self.compute(ctx), patch.object(dem, "sample_with_zoom", side_effect=AssertionError):
                actual = sample_site(DEMHeights(dem), lat, lon, 7., landform_m=distance)
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)

        lat[0], lon[-1] = 85.0511, -179.99999
        expected = sample_site(DEMHeights(dem), lat, lon, 22.)
        with self.compute(ctx), patch.object(dem, "cardinal_heights", side_effect=AssertionError):
            actual = sample_site(DEMHeights(dem), lat, lon, 22.)
        for a, b in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(a, b, strict=True)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_resident_rasters_match_edges_wrap_missing_and_replacement(self):
        ctx = self.context()
        rng = np.random.default_rng(1819)
        dem = Elevation([])
        tiles = [(1, x, y) for x in range(2) for y in range(2)]

        def add(tile):
            heights = rng.integers(-100000, 600000, (33, 57)).astype(float) / 256
            heights.flags.writeable = False
            dem.receipts[tile] = {}
            dem._rasters[tile] = heights

        for tile in tiles:
            add(tile)
        # Exercise a full dispatch and a partial group at a nonzero offset.
        lat = rng.uniform(-84., 84., 262144 + 32769)
        lon = rng.uniform(-180., 180., len(lat))
        lat[:10000] = rng.uniform(-2., 2., 10000)
        lon[:10000] = rng.uniform(-1., 1., 10000)
        lon[::11] = np.nextafter(180., 0.)
        lon[1::11] = np.nextafter(-180., 0.)
        lat[2::11] = lon[2::11] = 0.

        def check(*, complete=False):
            expected = dem.sample_with_zoom(lat, lon, allow_missing=True)
            with self.compute(ctx), patch.object(dem, "_fill_world", wraps=dem._fill_world) as fallback:
                actual = dem.sample_with_zoom(lat, lon, allow_missing=True)
                if complete:
                    fallback.assert_not_called()
                else:
                    self.assertLess(len(fallback.call_args.args[0]), len(lat))
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)

        check(complete=True)
        del dem.receipts[tiles[0]]
        check()
        add((0, 0, 0))
        check()
        add(tiles[0])
        with self.compute(ctx):
            original = dem.sample(lat, lon)
            add(tiles[0])
            changed = dem.sample(lat, lon)
        self.assertTrue(np.any(original != changed))
        np.testing.assert_array_equal(changed, dem.sample(lat, lon))
        self.assertIsNone(terrarium_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_no_speculative_reads_or_mutable_reuse(self):
        ctx = self.context()
        dem = Elevation([])
        tile = (0, 0, 0)
        dem.receipts[tile] = {}
        lat = np.zeros(32768)
        with self.compute(ctx), patch.object(dem, "_fill_world", wraps=dem._fill_world) as fallback:
            with (
                patch.object(dem, "raster", side_effect=ValueError("not loaded")),
                self.assertRaisesRegex(ValueError, "not loaded"),
            ):
                dem.sample(lat, 0)
            dem._rasters[tile] = np.ones((3, 3))
            np.testing.assert_array_equal(dem.sample(lat, 0), 1)
            dem._rasters[tile][:] = 2
            np.testing.assert_array_equal(dem.sample(lat, 0), 2)
            self.assertEqual(fallback.call_count, 3)
