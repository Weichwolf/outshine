"""Replay crown irradiance in local and Earth-centred metric frames."""

import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.materials.canopy_material import (
    CANOPY_LIGHT_HEIGHT_M,
    CANOPY_RAY_STEPS,
    ROOTED_SHADOW_SUBDIVISIONS,
    _sky_visibility,
    _sun_visibility,
    crown_sky_kernel,
    rooted_crown_horizon,
    rooted_lighting,
)
from outshine.materials.meadow_material import (
    _raster,
    canopy_tile,
    sward_mask_kernel,
    sward_shadow_tile,
)
from outshine.rendering.image import gl_context
from outshine.terrain.horizon_cover import (
    COVER_CODES,
    WoodlandSupport,
    _woodland_pixels,
    woodland_pixels_kernel,
)
from outshine.vegetation import GroundCoverPlan, _cell_streams
from outshine.vegetation.canopy_footprint import (
    CrownFloor,
    CrownPlan,
    crown_grid_kernel,
)
from outshine.vegetation.canopy_light import CanopyLight, canopy_depth_kernel
from outshine.vegetation.plant_sites import (
    earth_pattern,
    earth_patterns,
    patch_density,
    pattern_kernel,
)
from outshine.vegetation.woodland_habitat import WOODLAND_THRESHOLD, WoodlandSample
from outshine.vegetation.woodland_sites import (
    geographically_spaced_sites,
    stem_spacing_kernel,
)
from outshine.weather.climate_normals import (
    ClimateNormals,
    climate_normals,
    growing_climate,
    root_zone_kernel,
)


class CanopyComputeTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering.canopy_compute import canopy_compute
        except ImportError as error:
            self.skipTest(f"GLSL unavailable: {error}")
        self.compute = canopy_compute

    def context(self, *, require_compute=True):
        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - platform-specific glcontext errors
            self.skipTest(f"GLSL unavailable: {error}")
        self.addCleanup(ctx.release)
        from outshine.rendering.canopy_compute import supports_compute

        if require_compute and not supports_compute(ctx):
            self.skipTest("OpenGL compute unavailable")
        return ctx

    def test_legacy_context_keeps_cpu_path(self):
        with self.compute(SimpleNamespace(version_code=330)):
            self.assertIsNone(canopy_depth_kernel.get())
            self.assertIsNone(woodland_pixels_kernel.get())
            self.assertIsNone(root_zone_kernel.get())
            self.assertIsNone(pattern_kernel.get())
            self.assertIsNone(crown_sky_kernel.get())
            self.assertIsNone(crown_grid_kernel.get())
            self.assertIsNone(sward_mask_kernel.get())
            self.assertIsNone(stem_spacing_kernel.get())
            self.assertIsNone(_cell_streams.cell_seed_kernel.get())
            self.assertIsNone(_cell_streams.site_draw_kernel.get())

    def test_periodic_meadow_raster_matches_overpaint_and_shadow_union(self):
        ctx = self.context()
        # Thin tips at half-pixel crossings, a collapsed tip wrapping through
        # column zero, a horizontal blade and overlapping heights.
        triangles = np.array([
            [[-16, 0], [-15, 1], [24, 48]],
            [[2, 10], [-3, 12], [-3, 12]],
            [[61, 63], [68, 63], [61, 63]],
            [[1, 9], [1, 11], [9, 10]],
            [[63, 57], [61, 68], [68, 70]],
        ], dtype=float)
        heights = np.array([0.25, 0.5, 0.3, 0.2, 0.3])
        mask = _raster(triangles, 64)
        field = _raster(triangles, 64, heights)
        sun = (-0.6, 0.8, 0.01)
        shadow = sward_shadow_tile(sun, 192)
        canopy = canopy_tile(np.random.default_rng(12), 512)
        with self.compute(ctx), patch("outshine.materials.meadow_material.ImageDraw.Draw", side_effect=AssertionError):
            np.testing.assert_array_equal(_raster(triangles, 64), mask)
            np.testing.assert_array_equal(_raster(triangles, 64, heights), field)
            np.testing.assert_array_equal(sward_shadow_tile(sun, 192), shadow)
            np.testing.assert_array_equal(canopy_tile(np.random.default_rng(12), 512), canopy)
        self.assertIsNone(sward_mask_kernel.get())

    def test_patterns_cross_dateline_and_match_cpu_on_strided_inputs(self):
        ctx = self.context()
        points = np.random.default_rng(3491).uniform(-500, 500, (8193, 4))[:, :3]
        points[0] = 0
        xy = points[:, :2]
        for lon, seed, spacing in ((179.999, -17, .125), (-179.999, 2**44 + 5, 6.3)):
            source = SimpleNamespace(lon=lon, lat=-31., metres=np.array([95000., 111000.]))
            field = earth_pattern(points, seed, spacing)
            density = patch_density(source, xy, seed, scale=spacing)
            with self.compute(ctx), patch("outshine.vegetation.plant_sites._uniform_bits", side_effect=AssertionError):
                np.testing.assert_array_equal(earth_pattern(points, seed, spacing), field)
                np.testing.assert_array_equal(patch_density(source, xy, seed, scale=spacing), density)
            self.assertIsNone(pattern_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_pattern_batches_match_cpu_in_field_order_with_partial_workgroup(self):
        points = np.random.default_rng(3999).uniform(-6e6, 6e6, (8193, 4))[:, :3]
        fields = ((-1, 38.), (2**44 + 1, 130.), (5, 6.), (6, 27.), (7, 7.), (8, 210.))
        expected = tuple(earth_pattern(points, *field) for field in fields)
        with self.compute(self.context()):
            kernel = pattern_kernel.get()
            for size in (5, 2, 1, 6):
                with patch("outshine.vegetation.plant_sites.pattern_kernel") as hook:
                    hook.get.return_value.side_effect = kernel
                    result = earth_patterns(points, *fields[:size])
                    self.assertEqual(hook.get.return_value.call_count, 1 if size <= 5 else 7)
                np.testing.assert_array_equal(result, expected[:size])

    def test_pattern_fallback_for_unsupported_coordinates(self):
        points = np.ones((8193, 3))
        source = SimpleNamespace(lon=0., lat=90., metres=np.array([1e-8, 111000.]))
        with self.compute(self.context()):
            kernel = pattern_kernel.get()
            self.assertIsNone(kernel(points.astype(np.float32), 1, 1.))
            self.assertIsNone(kernel(points, 1, .0001))
            self.assertIsNone(kernel(points[:, :2], 1, 1., source=source))
            points[0, 0] = np.nan
            self.assertIsNone(kernel(points, 1, 1.))
            with patch("outshine.vegetation.plant_sites.pattern_kernel") as hook:
                earth_pattern(points[1:10], 1, 1.)
                patch_density(source, points[1:10, :2], 1)
                hook.get.assert_not_called()

    def test_cell_streams_match_cpu_for_sparse_and_dense_plans(self):
        ctx = self.context()
        if "GL_ARB_gpu_shader_int64" not in ctx.extensions:
            self.skipTest("64-bit shader integers unavailable")
        cells = np.random.default_rng(3491).integers(-40000000, 40000000, (8193, 2), dtype="<i8")
        for density, seed in ((3.072, 0), (12., 2**64 - 1)):
            plan = GroundCoverPlan(seed, density)
            expected = plan.sites((-40, -8), (11, 41))
            with self.compute(ctx):
                kernel = _cell_streams.cell_seed_kernel.get()
                for purpose in (b"count", b"sites"):
                    data = kernel(plan._prefix, cells, purpose)
                    self.assertEqual(data, b"".join(
                        _cell_streams.cell_digest(plan._prefix, cell, purpose) for cell in cells
                    ))
                actual = plan.sites((-40, -8), (11, 41))
                for key in expected:
                    np.testing.assert_array_equal(actual[key], expected[key])
            self.assertIsNone(_cell_streams.cell_seed_kernel.get())
            self.assertIsNone(_cell_streams.site_draw_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_plant_draws_replay_counts_and_attributes_in_cell_order(self):
        ctx = self.context()
        if "GL_ARB_gpu_shader_int64" not in ctx.extensions:
            self.skipTest("64-bit shader integers unavailable")
        cells = np.random.default_rng(3999).integers(-40000000, 40000000, (8193, 2), dtype="<i8")
        for mean in (.25, 3.072, 9.999):
            plan = GroundCoverPlan(2**64 - 1, mean)
            expected = _cell_streams.counts(plan._prefix, cells, mean)
            attributes = _cell_streams.site_draws(plan._prefix, cells, expected)
            with self.compute(ctx), patch.object(_cell_streams, "draw", side_effect=AssertionError):
                actual = _cell_streams.counts(plan._prefix, cells, mean)
                np.testing.assert_array_equal(actual, expected)
                draws = _cell_streams.site_draws(plan._prefix, cells, actual)
                np.testing.assert_array_equal(draws, attributes)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_long_plant_stream_falls_back_without_truncating_the_cell(self):
        ctx = self.context()
        if "GL_ARB_gpu_shader_int64" not in ctx.extensions:
            self.skipTest("64-bit shader integers unavailable")
        cells = np.column_stack((np.arange(1025), np.zeros(1025, dtype=int)))
        counts = np.ones(len(cells), dtype=np.int64)
        counts[-1] = 129
        plan = GroundCoverPlan(3999, 1.)
        expected = _cell_streams.site_draws(plan._prefix, cells, counts)
        with self.compute(ctx):
            actual = _cell_streams.site_draws(plan._prefix, cells, counts)
            np.testing.assert_array_equal(actual, expected)

    def test_bad_cell_seed_readback_reverts_to_cpu_for_the_view(self):
        ctx = self.context()
        if "GL_ARB_gpu_shader_int64" not in ctx.extensions:
            self.skipTest("64-bit shader integers unavailable")
        plan = GroundCoverPlan(951, 2)
        expected = plan.sites((0, 0), (32, 32))
        with self.compute(ctx):
            with patch("outshine.rendering.canopy_compute.cell_digest", return_value=b"invalid"):
                actual = plan.sites((0, 0), (32, 32))
            for key in expected:
                np.testing.assert_array_equal(actual[key], expected[key])
            kernel = _cell_streams.cell_seed_kernel.get()
            self.assertIsNone(kernel(plan._prefix, np.zeros((1024, 2), dtype="<i8"), b"sites"))

    def test_competing_stems_match_world_distances_and_geographic_ties(self):
        ctx = self.context()
        rng = np.random.default_rng(731)
        xy = rng.uniform(-800., 800., (32771, 2))
        rank = rng.integers(0, 8, len(xy)).astype(float)
        # The centre pair spans the date line. Equal positions break ties by input order.
        xy[:5] = [[-1., 0.], [1., 0.], [1., 0.], [1., 2.], [1., 4.]]
        rank[:5] = 0
        for lat, lon in ((0., 180.), (52., -89.), (-86., 40.)):
            source = SimpleNamespace(lat=lat, lon=lon, metres=np.array([111320 * np.cos(np.deg2rad(lat)), 110574.]))
            args = source, xy, rank, 2.9
            expected = geographically_spaced_sites(*args)
            with self.compute(ctx), patch("outshine.vegetation.woodland_sites.cKDTree", side_effect=AssertionError):
                for _ in range(2):
                    np.testing.assert_array_equal(geographically_spaced_sites(*args), expected)
        self.assertIsNone(stem_spacing_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_stem_grid_includes_exact_limit_and_defers_overfull_buckets(self):
        ctx = self.context()
        earth = np.zeros((32768, 3))
        earth[:, 0] = 6378137.
        earth[:, 1] = np.arange(len(earth)) * 10.
        earth[:4, 1] = [-2., 0., 2., np.nextafter(4., 5.)]
        rank = np.arange(len(earth), dtype=float)
        lon, lat = earth[:, 1:].T
        with self.compute(ctx):
            kernel = stem_spacing_kernel.get()
            keep = kernel(earth, lon, lat, rank, 2.)
            np.testing.assert_array_equal(keep[:4], [True, False, False, True])
            self.assertTrue(keep[4:].all())
            self.assertIsNone(kernel(earth[:5], lon[:5], lat[:5], rank[:5], 2.))
            earth[:300, 1] = 0.
            self.assertIsNone(kernel(earth, lon, lat, rank, 2.))

    def test_crown_blocks_preserve_root_order_at_clipped_edges(self):
        ctx = self.context()
        rng = np.random.default_rng(701)
        first = np.array([-93, 21])
        origin = np.array([11.25, -90.5])
        size = np.array([131, 105])
        pitch = 3.0
        low = origin + (first + .5) * pitch
        high = low + (size - 1) * pitch
        roots = rng.uniform(low - 100., high + 100., (18000, 2))
        roots[:4] = [low - 12, high + 12, low + 12, high - 12]
        roots[4:2048] = low + 24
        plan = CrownPlan(roots, rng.uniform(0., 90., len(roots)))
        height = rng.uniform(1., 40., len(roots))
        for radius, levels, metric, accelerated in (
            (12., height, None, True), (16.1, None, None, True),
            (24., height, None, True), (26., None, None, False),
            (6., None, np.array([[.95, .08], [.08, .72]]), True),
            (8., height, np.diag([.4, 1.]), True),
            (8., None, np.diag([1., .25]), False),
        ):
            args = origin, first, size, pitch, radius
            expected = plan.grid_moments(*args, height=levels, metric=metric)
            with self.compute(ctx):
                kernel = crown_grid_kernel.get()
                calls = []

                def record(*args, kernel=kernel, calls=calls):
                    result = kernel(*args)
                    calls.append(result is not None)
                    return result

                token = crown_grid_kernel.set(record)
                try:
                    actual = plan.grid_moments(*args, height=levels, metric=metric)
                finally:
                    crown_grid_kernel.reset(token)
            self.assertEqual(calls, [accelerated])
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b)
        self.assertIsNone(crown_grid_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_crown_height_retries_only_overflowing_tiles(self):
        ctx = self.context()
        rng = np.random.default_rng(362)
        xy = rng.uniform(30., 180., (2048, 2))
        xy[0] = 1.5
        area = rng.uniform(0., 80., len(xy))
        height = rng.uniform(1., 40., len(xy))
        envelope = CrownPlan(xy, area).envelope(height, shapely.box(0., 0., 192., 192.))
        tile = np.s_[4:36, 4:36]
        calls = []

        def record(*args, **kwargs):
            result = kernel(*args, **kwargs)
            calls.append((kwargs.get("resolve", False), result is not None))
            return result

        # One saturated crown fits the sparse retry buffer. A full tile
        # of saturated crowns at the midpoint must use the dense fallback.
        for affected, level, expected_calls in (
            (1, 1., [(True, True)]),
            (1, 1. + 2.**-24, [(True, True)]),
            (len(xy), 1. + 2.**-24, [(True, False), (False, True)]),
        ):
            height[:affected] = level
            area[:affected] = 10000.
            expected = envelope.height_grid(*tile, 2)
            calls.clear()
            with self.compute(ctx):
                kernel = crown_grid_kernel.get()
                token = crown_grid_kernel.set(record)
                try:
                    actual = envelope.height_grid(*tile, 2)
                finally:
                    crown_grid_kernel.reset(token)
            self.assertEqual(calls, expected_calls)
            self.assertEqual(actual.dtype, np.float32)
            np.testing.assert_array_equal(actual, expected)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_rooted_sky_matches_height_halo_and_partial_tiles(self):
        ctx = self.context(require_compute=False)
        from outshine.rendering.compute import supports_compute

        rng = np.random.default_rng(91)
        pad = (CANOPY_RAY_STEPS[-1] + 1) * ROOTED_SHADOW_SUBDIVISIONS
        with self.compute(ctx):
            kernel = crown_sky_kernel.get()
            for rows, cols, spacing in ((512, 512, 6.), (81, 179, 4.75), (64, 64, 7.1)):
                pitch = np.float64(spacing)
                tile = np.s_[pad:-pad, pad:-pad]
                height = rng.uniform(0., 24., (rows + 2 * pad, cols + 2 * pad)).astype(np.float32)
                if rows == 64:
                    # All occluders are outside the receiver block.
                    height[tile] = 0.
                expected = _sky_visibility(height[tile], partial(rooted_crown_horizon, height, tile, pitch))
                actual = kernel(height, pad, pitch)
                self.assertEqual(actual.dtype, np.float32)
                np.testing.assert_allclose(actual, expected, rtol=0., atol=4e-7)
                for direction in ((0., -1.), (-0.8, 0.6), (np.cos(1.1), np.sin(1.1))):
                    slope = kernel(height, pad, pitch, direction)
                    if supports_compute(ctx):
                        np.testing.assert_array_equal(slope, rooted_crown_horizon(height, tile, pitch, direction))
                    else:
                        self.assertIsNone(slope)
                np.testing.assert_array_equal(kernel(height, pad, pitch), actual)
            self.assertIsNone(kernel(height.astype(float), pad, pitch))
            self.assertIsNone(kernel(height, pad - 2, pitch))
            self.assertIsNone(kernel(height[:-1], pad, pitch))
        self.assertIsNone(crown_sky_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_crown_light_matches_interleaved_receiver_mean(self):
        ctx = self.context()
        rng = np.random.default_rng(314)
        pad = (CANOPY_RAY_STEPS[-1] + 1) * ROOTED_SHADOW_SUBDIVISIONS
        rows, cols = 82, 178
        height = rng.uniform(0., 24., (rows + 2 * pad, cols + 2 * pad)).astype(np.float32)
        centre = height[pad:-pad, pad:-pad]
        weight = rng.random((rows, cols), dtype=np.float32)
        weight[::3] = 0.
        # In full shade the weighted sum lands exactly halfway between two float32 values.
        centre[:2, :2] = 0.
        height[pad + 2:pad + 5, pad - 4:pad + 2] = 24.
        weight[:2, :2] = ((0.00039612004, 2.6628162e-05), (0.00070181274, 0.00013894089))
        pitch = np.float64(6.)
        direction = (-0.8, 0.6)
        with self.compute(ctx):
            kernel = crown_sky_kernel.get()
            sky = kernel(height, pad, pitch)
            horizon = kernel(height, pad, pitch, direction)
            for slope in (0.03, 0.65, 4.):
                sun = _sun_visibility(centre, (*direction, slope), lambda _: horizon)
                channels = sun * weight, sky * weight, centre * (weight / CANOPY_LIGHT_HEIGHT_M), weight
                packed = np.stack(channels, axis=-1).reshape(rows // 2, 2, cols // 2, 2, 4)
                actual = kernel(height, pad, pitch, direction, receivers=(sky, weight, slope))
                np.testing.assert_array_equal(actual, packed.mean(axis=(1, 3)).astype(np.float32))
                diffuse, light = kernel(height, pad, pitch, direction, receivers=(None, weight, slope))
                np.testing.assert_array_equal(diffuse, sky, strict=True)
                np.testing.assert_array_equal(light, actual, strict=True)
            np.testing.assert_array_equal(kernel(height, pad, pitch), sky)
            self.assertIsNone(kernel(height[:-1], pad, pitch, direction, receivers=(sky[:-1], weight[:-1], slope)))
            self.assertIsNone(kernel(height, pad, pitch, direction, receivers=(sky, weight[:, :-1], slope)))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_paired_receivers_keep_boundary_shadows_and_last_tile(self):
        ctx = self.context()
        xy = np.array([[357., 150.], [363., 153.], [750., 153.]])
        plan = CrownPlan(xy, np.array([62., 85., 88.]))
        floor = CrownFloor(plan.area, np.zeros_like(xy))
        envelope = plan.envelope([14., 18., 17.], shapely.box(0, 0, 1104, 336), floor=floor)
        beam = (.72, .42, .16)
        with self.compute(ctx), patch("outshine.materials.canopy_material.ROOTED_SHADOW_TILE", 64):
            with patch("outshine.materials.canopy_material._paired_receivers", iter):
                expected = rooted_lighting(envelope, beam, 1.4)
            with patch.object(type(envelope), "height_grid", wraps=envelope.height_grid) as heights:
                actual = rooted_lighting(envelope, beam, 1.4)
            self.assertEqual(heights.call_count, 2)
            for field, reference in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(field, reference, strict=True)

    def test_fresh_crown_sky_reuses_heights_and_cache_keeps_beam_live(self):
        ctx = self.context()
        plan = CrownPlan(np.array([[3., 3.], [9., 15.]]), np.array([62., 85.]))
        envelope = plan.envelope([14., 18.], shapely.box(-180., -180., 180., 180.))
        east, west = (.72, .42, .16), (-.72, .42, .16)
        with TemporaryDirectory() as directory, self.compute(ctx):
            source = SimpleNamespace(lat=0., lon=0., cover_cache=Path(directory))
            expected, _ = rooted_lighting(envelope, west, 1.4)
            calls = []
            kernel = crown_sky_kernel.get()

            def trace(*args, **kwargs):
                calls.append(kwargs["receivers"][0] is None)
                return kernel(*args, **kwargs)

            token = crown_sky_kernel.set(trace)
            try:
                initial, _ = rooted_lighting(envelope, east, 1.4, source=source)
                with patch.object(type(envelope), "height_grid", side_effect=AssertionError):
                    moved, _ = rooted_lighting(envelope, west, 1.4, source=source)
            finally:
                crown_sky_kernel.reset(token)
            self.assertEqual(calls, [True, False])
            np.testing.assert_array_equal(moved, expected, strict=True)
            np.testing.assert_array_equal(moved[..., 1:], initial[..., 1:])
            self.assertFalse(np.array_equal(moved[..., 0], initial[..., 0]))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_generated_projection_matches_quarter_sampling_and_partial_refresh(self):
        from outshine.materials.far_vegetation import WoodlandOptics
        from outshine.terrain import horizon_cover as cover

        ctx = self.context()
        rng = np.random.default_rng(83)
        shape = (253, 265)
        paths = cover.TerrainField(rng.uniform(1, 4, (45, 55, 1)).astype("f4"), shape)
        nodes = rng.random((91, 97, 8), dtype="f4")
        nodes[:3, :, 3] = 1
        nodes[..., 4:] *= 1 - nodes[..., 3, None]
        ground = cover.TerrainField(nodes, shape, sampled_litter=True)
        conifer, broadleaf = cover.BACKGROUND_FOREST_CODES[1:]
        codes = rng.choice([0, conifer, broadleaf], size=(506, 530)).astype("u1")
        stocking = rng.integers(0, 256, size=codes.shape, dtype="u1")
        woodland = {
            code: WoodlandOptics(.7, rng.random(4), rng.random(4), ratio)
            for code, ratio in ((conifer, 1.), (broadleaf, .34))
        }
        source = SimpleNamespace(lat=0., lon=0., metric=lambda lon, lat: np.column_stack((lon, lat)))
        view = SimpleNamespace(distance=lambda xy: np.full(len(xy), 5300.))
        roots = np.array([[410., 270.], [523., 304.]])
        plan = CrownPlan(roots, np.array([600., 850.]))
        rooted = plan.cover(shapely.box(200, 150, 680, 380))
        omitted = np.array([.8, .2], dtype="f4")

        def draw(cache):
            source.cover_cache = cache
            with (
                patch.object(cover, "woodland_view_field", return_value=paths),
                patch.object(cover, "open_ground_field", return_value=ground),
            ):
                return cover.regional_vegetation(
                    codes, np.full((256, 4), 90, dtype="u1"), np.ones(shape), np.zeros(2),
                    np.full(2, 12.), 880, woodland=woodland, source=source, crown_view=view,
                    stocking=stocking, open_ground=object(), rooted_cover=rooted,
                    omitted_fraction=omitted, stocked_depth=np.float64(.31), moss_suitability=np.float64(.21),
                )

        def compare(actual, expected):
            for name in ("pixels", "roughness", "woodland_profile"):
                np.testing.assert_array_equal(getattr(actual, name), getattr(expected, name))

        expected = draw(None)
        with TemporaryDirectory() as directory, self.compute(ctx):
            with patch.object(cover, "sampled_woodland", side_effect=AssertionError):
                first = draw(Path(directory))
                compare(first, expected)
                compare(draw(Path(directory)), expected)
            omitted[:] = [0., 1.]
            paths.nodes[4, 7] = 6.
            updated = draw(Path(directory))
        self.assertIsNone(cover.projection_kernel.get())
        compare(updated, draw(None))
        self.assertFalse(np.array_equal(first.pixels, updated.pixels))

    def test_horizon_projection_preserves_rooted_quarters_and_cached_neighbours(self):
        from outshine.materials.far_vegetation import WoodlandOptics
        from outshine.terrain import horizon_cover as cover

        ctx = self.context()
        rng = np.random.default_rng(813)
        shape = (261, 271)
        paths = cover.TerrainField(rng.uniform(1, 4, (35, 43, 1)).astype("f4"), shape)
        nodes = rng.random((64, 79, 8), dtype="f4")
        nodes[:4, :, 3] = 1
        nodes[..., 4:] *= 1 - nodes[..., 3, None]
        ground = cover.TerrainField(nodes, shape, sampled_litter=True)
        codes = rng.choice(cover.BACKGROUND_FOREST_CODES, size=(522, 542))
        stocking = rng.integers(0, 256, size=codes.shape, dtype="u1")
        woodland = {
            code: WoodlandOptics(.7, rng.random(4), rng.random(4), ratio)
            for code, ratio in zip(cover.BACKGROUND_FOREST_CODES[1:], (1., .34), strict=True)
        }
        stands = cover._woodland_cells(codes.reshape(shape[0], 2, shape[1], 2), woodland)
        base = rng.integers(0, 256, size=(*shape, 4), dtype="u1")
        plan = CrownPlan(np.array([[110., 210.]]), np.array([600.]))
        rooted = plan.cover(shapely.box(88.25, 193.75, 130.75, 242.25))

        def draw(cache, roots):
            pixels, profile = base.copy(), np.zeros_like(base)
            with patch.object(cover, "woodland_view_field", return_value=paths):
                cover.apply_horizon_closure(
                    pixels, profile, codes, np.zeros(2), np.array(shape[::-1]), SimpleNamespace(cover_cache=cache, lat=0., lon=0.),
                    woodland, stands, structure=None, stocking=stocking, ground=ground, soil=np.full(4, .3, dtype="f4"),
                    moss_suitability=np.float64(.21), rooted_cover=roots, stocked_depth=np.float64(.31),
                    crown_view=object(),
                )
            return pixels, profile

        plain = draw(None, None)
        expected = draw(None, rooted)
        self.assertFalse(np.array_equal(plain[1], expected[1]))
        with TemporaryDirectory() as directory, self.compute(ctx):
            with patch.object(cover, "_paint_closure", side_effect=AssertionError):
                np.testing.assert_array_equal(draw(None, None), plain)
            with patch.object(cover, "_paint_closure", wraps=cover._paint_closure) as paint:
                np.testing.assert_array_equal(draw(Path(directory), rooted), expected)
                self.assertLess(np.count_nonzero(paint.call_args.args[7]), 2500)
                paths.nodes[3, 6] = 8.
                updated = draw(Path(directory), rooted)
                self.assertEqual(paint.call_count, 2)
        self.assertIsNone(cover.horizon_kernel.get())
        np.testing.assert_array_equal(updated, draw(None, rooted))
        self.assertFalse(np.array_equal(updated[0], expected[0]))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_growing_climate_reuses_root_height_and_preserves_annual_grid(self):
        ctx = self.context()
        climate = climate_normals()
        rng = np.random.default_rng(465)
        size = 16385
        lat = rng.uniform(-90., 90., size)
        lon = rng.uniform(-190., 190., size)
        lat[:4] = [-90., 90., 0., 0.]
        lon[:4] = [-180., 180., 179.9999, -179.9999]
        elevation = rng.uniform(-250., 5400., size)
        elevation[4::17] = np.nan
        inputs = {
            "elevation_m": elevation, "capacity_mm": rng.uniform(0., 335., size),
            "infiltration": rng.uniform(.6, 1.4, size), "exposure": rng.uniform(.6, 1.4, size),
        }
        expected = growing_climate(climate, lat, lon, **inputs)
        with self.compute(ctx), patch.object(ClimateNormals, "sample", side_effect=AssertionError):
            actual = growing_climate(climate, lat, lon, **inputs)
            seasonal = climate.root_zone(lat, lon, 7, **inputs)
            again = growing_climate(climate, lat, lon, **inputs)
        np.testing.assert_array_equal(actual.annual, expected.annual)
        np.testing.assert_array_equal(again.annual, actual.annual)
        np.testing.assert_array_equal(actual[1:], (
            seasonal.water.deficit_mm, seasonal.water.deficit_fraction, seasonal.water.growing_use_mm,
            seasonal.thermal_days, seasonal.growing_temperature,
        ))
        np.testing.assert_array_equal(again[1:], actual[1:])
        np.testing.assert_allclose(actual[1:], expected[1:], rtol=1e-12, atol=1e-11)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_root_zone_matches_monthly_water_and_temperature_across_seasons(self):
        ctx = self.context()
        normals = climate_normals()
        rng = np.random.default_rng(301)
        size = 16_385
        latitude = rng.uniform(-90., 90., size)
        longitude = rng.uniform(-190., 190., size)
        latitude[:4] = [-90., 90., 0., 3.5]
        longitude[:4] = [-180., 180., 179.9999, -179.9999]
        elevation = rng.uniform(-250., 5400., size)
        elevation[::17] = np.nan
        inputs = {
            "capacity_mm": rng.uniform(0., 335., size), "elevation_m": elevation,
            "infiltration": rng.uniform(.6, 1.4, size), "exposure": rng.uniform(.6, 1.4, size),
            "runon_mm_day": rng.uniform(0., 1.1, size),
        }
        months = (1., 7.5, 12.8)
        references = [normals.root_zone(latitude, longitude, month, **inputs) for month in months]
        with self.compute(ctx), patch.object(ClimateNormals, "_root_batch", side_effect=AssertionError):
            for month, expected in zip(months, references, strict=True):
                actual = normals.root_zone(latitude, longitude, month, **inputs)
                for got, want in zip(actual, expected, strict=True):
                    np.testing.assert_allclose(got, want, rtol=1e-12, atol=1e-11)
        self.assertIsNone(root_zone_kernel.get())

    def test_root_zone_keeps_cpu_contract_for_small_or_nonfinite_queries(self):
        ctx = self.context()
        normals = climate_normals()
        points = np.linspace(-45., 45., 1025)
        infiltration = np.ones(len(points))
        infiltration[17] = np.nan
        for positions, field in ((points[:10], 1.), (points, infiltration), (points.astype("f4"), 1.)):
            args = positions, positions, 1.
            expected = normals.root_zone(*args, capacity_mm=90., infiltration=field)
            with self.compute(ctx), patch(
                "outshine.rendering.canopy_compute.CanopyCompute._program", side_effect=AssertionError,
            ):
                actual = normals.root_zone(*args, capacity_mm=90., infiltration=field)
            for got, want in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(got, want)

    def test_woodland_pixels_match_cpu_across_projection_and_support_boundaries(self):
        ctx = self.context()
        rng = np.random.default_rng(912)
        row, col = np.indices((257, 333))
        water = (row + col) % 19 == 0
        lower = np.array([-3400., -5500.])
        upper = np.array([5600., 4800.])
        support = WoodlandSupport(shapely.box(-800., -600., 230., 710.), 1300.)
        score, share = rng.random((2, 81, 91))
        # Exact classification thresholds and resolved stands below treeline.
        score[:6] = WOODLAND_THRESHOLD
        score[35:55] = 0.4
        share[35:55] = 0.375
        habitat = WoodlandSample(score, share)

        def draw():
            codes = np.where(water, COVER_CODES["water"], 0).astype(np.uint8)
            density = _woodland_pixels(codes, source, habitat, lower, upper, 80, support, 0xF321AB45)
            return codes, density

        for lat, lon in ((-78., 179.999), (0., 0.), (47., -123.)):
            source = SimpleNamespace(lat=lat, lon=lon)
            with patch("outshine.terrain.horizon_cover._support_columns", return_value=None):
                expected = draw()
            with self.compute(ctx), patch("outshine.terrain.horizon_cover._habitat_strip", side_effect=AssertionError):
                actual = draw()
            np.testing.assert_array_equal(actual, expected)
            self.assertIsNone(woodland_pixels_kernel.get())

    def test_stands_stay_resident_across_reordered_receiver_batches(self):
        self.check_stand_light(self.context(), rtol=1e-12, atol=1e-14)

    def test_fragment_light_reuses_local_and_earth_centred_stands(self):
        ctx = self.context(require_compute=False)
        with patch("outshine.rendering.canopy_compute.supports_compute", return_value=False):
            self.check_stand_light(ctx, rtol=0, atol=2e-6)

    def check_stand_light(self, ctx, *, rtol, atol):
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
                np.testing.assert_allclose(light(xy), expected, rtol=rtol, atol=atol)
                with (
                    patch("outshine.rendering.canopy_compute.light_grid", side_effect=AssertionError),
                    patch("outshine.rendering.crown_light.light_grid", side_effect=AssertionError),
                ):
                    np.testing.assert_allclose(light(xy[::-1]), expected[::-1], rtol=rtol, atol=atol)
            self.assertIsNone(canopy_depth_kernel.get())

    def test_fragment_light_preserves_cpu_fallback_for_sparse_and_short_queries(self):
        ctx = self.context(require_compute=False)
        roots = np.array([[0., 0.], [1e6, 1e6]])
        xy = np.column_stack((np.linspace(-25., 25., 4097), np.zeros(4097)))
        with (
            patch("outshine.rendering.canopy_compute.supports_compute", return_value=False),
            self.compute(ctx),
        ):
            kernel = canopy_depth_kernel.get()
            stand = CanopyLight([(roots, 3., 8., 1.8)]).stands[0]
            self.assertIsNone(kernel(stand, xy))
            self.assertIsNone(kernel(stand, xy[:4]))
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
