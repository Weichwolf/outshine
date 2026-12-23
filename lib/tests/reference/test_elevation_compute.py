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
            heights = rng.integers(-100000, 600000, (33, 57)).astype(np.float32) / 256
            heights.flags.writeable = False
            dem.receipts[tile] = {}
            dem._rasters[tile] = heights

        # Compare both CPU and GPU interpolation against full-width source rasters.
        reference = Elevation([])
        reference.receipts = dem.receipts.copy()
        reference._rasters = {key: values.astype(float) for key, values in dem._rasters.items()}

        # Repeated rows, an irregular tail and a partial second dispatch.
        lat = np.repeat(np.linspace(-4., 4., 257), 211)
        lon = rng.uniform(-5., 5., len(lat))
        lat[-221:] = rng.uniform(-4., 4., 221)
        for distance in (None, 380.):
            expected = sample_site(DEMHeights(reference), lat, lon, 7., landform_m=distance)
            cpu = sample_site(DEMHeights(dem), lat, lon, 7., landform_m=distance)
            for a, b in zip(cpu, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)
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

    def test_column_order_projects_only_distinct_parallels_and_restores_probe_order(self):
        from outshine.sources.tiles import _mercator_y
        from outshine.terrain.site import DEMHeights, site_and_grade

        dem = Elevation([])
        tile = (0, 0, 0)
        dem.receipts[tile] = {}
        raster = np.arange(128 * 128, dtype=np.float32).reshape(128, 128)
        raster.flags.writeable = False
        dem._rasters[tile] = raster
        lat = np.tile(np.linspace(-60., 60., 73), 80)
        lon = np.repeat(np.linspace(-100., 100., 80), 73)
        lat[-1] = 63.
        args = DEMHeights(dem), lat, lon, 140., 380., 22.
        expected = site_and_grade(*args)
        with self.compute(self.context()), patch("outshine.terrain.site._mercator_y", wraps=_mercator_y) as project:
            actual = site_and_grade(*args)
            project.assert_called_once()
            self.assertEqual(project.call_args.args[0].shape, (74, 7))
        for a, b in zip(actual[0] + actual[1], expected[0] + expected[1], strict=True):
            np.testing.assert_array_equal(a, b, strict=True)

    def test_mirrored_latitudes_share_projection_but_keep_each_longitude(self):
        from outshine.sources.tiles import _mercator_y
        from outshine.terrain.site import DEMHeights, site_and_grade

        dem = Elevation([])
        tile = (0, 0, 0)
        dem.receipts[tile] = {}
        raster = np.arange(128 * 128, dtype=np.float32).reshape(128, 128)
        raster.flags.writeable = False
        dem._rasters[tile] = raster
        half = np.linspace(-65., 65., 4096).reshape(16, 256)
        lat = np.concatenate((half, half[:, ::-1]), axis=1).ravel()
        lon = np.linspace(-120., 130., len(lat))
        args = DEMHeights(dem), lat, lon, 140., 380., 22.
        ctx = self.context()
        for count in (half.size, lat.size):
            if count == lat.size:
                lat[-1] = np.nextafter(lat[-1], 0.)
            original = lat.copy()
            expected = site_and_grade(*args)
            with self.compute(ctx), patch("outshine.terrain.site._mercator_y", wraps=_mercator_y) as project:
                actual = site_and_grade(*args)
                project.assert_called_once()
                self.assertEqual(project.call_args.args[0].shape, (count, 7))
            np.testing.assert_array_equal(lat, original)
            for a, b in zip(actual[0] + actual[1], expected[0] + expected[1], strict=True):
                np.testing.assert_array_equal(a, b, strict=True)
            self.assertNotEqual(actual[0].height[0], actual[0].height[511])

    def test_three_probe_radii_share_one_centre_across_tiles_and_missing_taps(self):
        from outshine.terrain.site import (
            DEMHeights,
            sample_grade,
            sample_site,
            site_and_grade,
        )

        ctx = self.context()
        rng = np.random.default_rng(3491)
        dem = Elevation([])
        for tile in ((12, 2048, 2048), (12, 2047, 2048), (11, 1024, 1023)):
            heights = rng.integers(-10000, 10000, (67, 47)).astype(np.float32) / 256
            heights.flags.writeable = False
            dem.receipts[tile] = {}
            dem._rasters[tile] = heights

        lat = np.repeat(np.linspace(-.05, .05, 211), 103)
        lon = rng.uniform(-.05, .05, len(lat))
        lat[-150:] = rng.uniform(-.05, .05, 150)
        lon[:2] = 0
        probe = DEMHeights(dem)
        for polar in (False, True):
            if polar:
                lat[:2], lon[:2] = [85.0511, -85.0511], [179.99999, -179.99999]
            expected = sample_site(probe, lat, lon, 140., landform_m=380.) + sample_grade(probe, lat, lon, 22.)
            with self.compute(ctx), patch.object(dem, "cardinal_heights", wraps=dem.cardinal_heights) as packed:
                site, grade = site_and_grade(probe, lat, lon, 140., 380., 22.)
                if polar:
                    packed.assert_not_called()
                else:
                    packed.assert_called_once()
                    self.assertEqual(packed.call_args.args[0].shape, (len(lat), 7, 2))
            for a, b in zip(site + grade, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)
            self.assertIs(site.height, grade[0])
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_resident_rasters_match_edges_wrap_missing_and_replacement(self):
        ctx = self.context()
        rng = np.random.default_rng(1819)
        dem = Elevation([])
        tiles = [(1, x, y) for x in range(2) for y in range(2)]

        def add(tile):
            heights = rng.integers(-100000, 600000, (33, 57)).astype(np.float32) / 256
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

    def test_point_queries_report_resident_levels_and_only_retry_missing_tiles(self):
        ctx = self.context()
        dem = Elevation([])
        for key in ((2, 0, 0), (1, 1, 0), (0, 0, 0)):
            dem.receipts[key] = {}
            raster = np.full((8, 8), 42, dtype=np.float32)
            raster.flags.writeable = False
            dem._rasters[key] = raster

        # Equal heights make the reported source level independently observable.
        lat = np.tile([78., 60., -45.], 12_000)
        lon = np.tile([-135., 90., 0.], 12_000)
        expected = dem.sample_with_zoom(lat, lon)
        np.testing.assert_array_equal(expected[1], np.tile([2, 1, 0], 12_000))
        with self.compute(ctx), patch.object(dem, "_sample_world", wraps=dem._sample_world) as retry:
            actual = dem.sample_with_zoom(lat, lon)
            retry.assert_not_called()
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)

            # A declared but unloaded middle level must not fall through to zoom zero.
            middle = (1, 1, 0)
            missing = dem._rasters.pop(middle)
            with patch.object(dem, "raster", return_value=missing):
                actual = dem.sample_with_zoom(lat, lon)
            retry.assert_called_once()
            self.assertEqual(len(retry.call_args.args[0]), 12_000)
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_packed_probes_use_finest_declared_tile_and_same_level_taps(self):
        ctx = self.context()
        dem = Elevation([])

        def add(key, value):
            dem.receipts[key] = {}
            raster = np.full((8, 8), value, dtype=np.float32)
            raster.flags.writeable = False
            dem._rasters[key] = raster

        add((2, 0, 0), 20)
        add((1, 0, 0), 10)
        add((1, 1, 0), 14)
        add((0, 0, 0), 3)
        # The middle site straddles two coarse rasters. The fine tile
        # has the same directory coordinates as a coarse one.
        world = np.array([
            [[.125, .125], [.11, .14], [.14, .11]],
            [[.5, .25], [.49, .26], [.51, .24]],
            [[.75, .75], [.74, .76], [.76, .74]],
        ])
        taps = world[:, [0, 1, 2, 0, 0], 0], world[:, [0, 0, 0, 1, 2], 1]
        expected = dem._sample_world(np.stack(taps, axis=-1).reshape(-1, 2))[0].reshape(-1, 5)
        with self.compute(ctx), patch.object(dem, "_sample_world", side_effect=AssertionError):
            np.testing.assert_array_equal(dem.cardinal_heights(world), expected)
            add((1, 1, 0), 18)
            self.assertEqual(dem.cardinal_heights(world)[1, 0], 14)
            # A new higher-resolution owner must supersede the old coarse hit.
            add((2, 3, 3), 22)
            world[2] = .875
            np.testing.assert_array_equal(dem.cardinal_heights(world)[2], 22)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_unavailable_fine_slot_never_exposes_a_coarser_raster(self):
        ctx = self.context()
        dem = Elevation([])
        for tile in ((2, 0, 0), (2, 1, 0), (1, 0, 0)):
            dem.receipts[tile] = {}
            raster = np.full((8, 8), tile[0], dtype=np.float32)
            raster.flags.writeable = False
            dem._rasters[tile] = raster
        fine = dem._rasters.pop((2, 1, 0))
        world = np.tile([.375, .125], (4, 3, 1))
        with self.compute(ctx), patch.object(dem, "raster", return_value=fine) as load:
            np.testing.assert_array_equal(dem.cardinal_heights(world), 2)
            load.assert_called_once_with((2, 1, 0))
            dem._rasters[(2, 1, 0)] = fine
            np.testing.assert_array_equal(dem.cardinal_heights(world), 2)
            load.assert_called_once()
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_directory_limit_preserves_missing_taps_and_lower_level_fallback(self):
        ctx = self.context()
        dem = Elevation([])
        for tile in ((2, 0, 0), (1, 0, 0), (1, 1, 0), (0, 0, 0)):
            dem.receipts[tile] = {}
            raster = np.full((8, 8), tile[0] + tile[1], dtype=np.float32)
            raster.flags.writeable = False
            dem._rasters[tile] = raster
        # Restrict the atlas to two slots. The remaining coarse tile
        # participates in an edge blend and the last level owns the south.
        world = np.repeat(np.array([[[.125, .125]], [[.484375, .25]], [[.75, .75]]]), 3, axis=1)
        with (
            patch("outshine.rendering.elevation_compute.MAX_BYTES", 2 * raster.nbytes),
            self.compute(ctx),
            patch.object(dem, "_sample_world", wraps=dem._sample_world) as fallback,
        ):
            result = dem.cardinal_heights(world)
            np.testing.assert_array_equal(result, np.repeat([[2.], [1.25], [0.]], 5, axis=1))
            self.assertEqual(len(fallback.call_args.args[0]), 10)
            # Split after two sites. Both the full block and its one-site
            # tail need CPU taps before the staging buffer can be reused.
            fallback.reset_mock()
            with patch("outshine.sources.elevation.COMPUTE_BLOCK", 10):
                split = dem.cardinal_heights(world)
            np.testing.assert_array_equal(split, result, strict=True)
            self.assertEqual([len(call.args[0]) for call in fallback.call_args_list], [5, 5])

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
            dem._rasters[tile] = np.ones((3, 3), dtype=np.float32)
            np.testing.assert_array_equal(dem.sample(lat, 0), 1)
            dem._rasters[tile][:] = 2
            np.testing.assert_array_equal(dem.sample(lat, 0), 2)
            self.assertEqual(fallback.call_count, 3)
