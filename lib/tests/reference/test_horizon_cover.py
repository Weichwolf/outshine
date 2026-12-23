import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.geodesy import (
    axes,
    ecef,
    local_metric,
    metres_at,
    orthographic_ecef,
)
from outshine.geometry.triangle_clip import clip_triangles
from outshine.materials.canopy_material import (
    CANOPY_RAY_STEPS,
    ROOTED_SHADOW_SUBDIVISIONS,
    _receiver_mean,
    canopy_lighting_tile,
    canopy_ray_path,
    canopy_transfer_texture,
    rooted_crown_horizon,
    rooted_lighting,
    toksvig_alpha_squared,
)
from outshine.materials.far_vegetation import (
    SPARSE_VEGETATION,
    WoodlandOptics,
    filtered_litter_optics,
    filtered_vegetation_surface,
    unresolved_canopy_cover,
    vegetation_fractions,
    visible_fractions,
    woodland_floor_optics,
)
from outshine.materials.palette import SURFACES
from outshine.materials.salt_crust import SALT_CRUST
from outshine.terrain import cover_cache, horizon_cover
from outshine.terrain.horizon_cover import (
    COVER_CODES,
    COVER_MATERIALS,
    TerrainField,
    WoodlandSupport,
    _habitat_axis,
    _habitat_strip,
    _rooted_sampler,
    _woodland_cells,
    crown_floor,
    fill_atlas_cover,
    open_ground_field,
    rasterize_cover,
    rasterize_samples,
    regional_vegetation,
    sampled_woodland,
    subpixel_mean,
    terrain_field,
    vegetation_contrast,
)
from outshine.terrain.land_cover import cover_material
from outshine.terrain.mineral_surfaces import WEATHERED_GRANITE
from outshine.vegetation.canopy_footprint import (
    CROWN_ENVELOPE_RADIUS_M,
    CROWN_ENVELOPE_TEXEL_M,
    CrownFloor,
    CrownPlan,
    omitted_crown_roots,
)
from outshine.vegetation.canopy_light import (
    CanopyLight,
    StandGroundLight,
    canopy_litter_cover,
    mean_canopy_transmission,
)
from outshine.vegetation.default_cover import GroundVegetationPrior
from outshine.vegetation.forest_inventory import ForestStructure
from outshine.vegetation.landscape_cover import open_ground_optics
from outshine.vegetation.open_ground import (
    BANK_INFLUENCE_M,
    OpenGroundHabitat,
    OpenGroundSample,
    _bank_reach,
    _dense_bank_distances,
)
from outshine.vegetation.plant_sites import PATTERN_BATCH, earth_pattern
from outshine.vegetation.plants.picea import abies
from outshine.vegetation.regional_canopy import (
    CrownView,
    ordinary_crown_depth,
    ordinary_crown_normal_lengths,
    ordinary_crown_projection,
    unresolved_woodland_share,
    woodland_visibility,
)
from outshine.vegetation.woodland_habitat import (
    WOODLAND_CELLS_PER_DEGREE,
    WOODLAND_THRESHOLD,
    WoodlandHabitat,
    WoodlandSample,
    woodland_establishment,
    woodland_footprint,
)
from outshine.weather.climate_normals import ClimateSample
from pyproj import Proj
from scipy.ndimage import map_coordinates


def material_pixel(name):
    colour, roughness = COVER_MATERIALS[name]
    return np.rint(np.array((*colour, roughness)) * 255).astype(int)


def woodland_weather(root_zone):
    return SimpleNamespace(
        root_zone=root_zone,
        sample=lambda *_, **__: ClimateSample(0.55, 20.0),
    )


class HorizonCoverTest(unittest.TestCase):
    def test_regular_crown_windows_keep_exact_order_without_a_neighbour_tree(self):
        rng = np.random.default_rng(231)
        roots = rng.uniform(-900., 900., (25000, 2))
        roots[:4] = [(-128, -60), (128, 60), (-128, 60), (128, -60)]
        plan = CrownPlan(roots, np.ones(len(roots)))
        for limits in ((128., 60.), (4000., 72.), (2., 0.1), (257., 152.)):
            high = np.array(limits)
            expected = np.flatnonzero(np.all(np.abs(roots) <= high, axis=1))
            np.testing.assert_array_equal(plan._window(-high, high), expected)
        self.assertNotIn("roots", vars(plan))
        np.testing.assert_array_equal(plan.roots.data, roots)

    def test_crown_receivers_match_interleaved_and_floor_reductions(self):
        rng = np.random.default_rng(697)
        for rows, cols in ((13, 5), (1, 9), (6, 1), (1, 1)):
            shape = rows, 2, cols, 2
            for dtype in (np.float32, np.float64):
                planes = [rng.random(shape, dtype=dtype)]
                planes.extend(rng.random(shape, dtype=np.float32) for _ in range(3))
                rgba = np.stack(planes, axis=-1)
                expected = rgba.mean(axis=(1, 3))
                for i, plane in enumerate(planes):
                    np.testing.assert_array_equal(
                        _receiver_mean(plane, rgba_dtype=rgba.dtype), expected[..., i], strict=True,
                    )
                    np.testing.assert_array_equal(
                        _receiver_mean(plane), plane.mean(axis=(1, 3)), strict=True,
                    )

    def test_crown_horizon_matches_independent_bilinear_samples(self):
        # Cross a receiver strip boundary and finish with a short strip.
        height = np.random.default_rng(933).random((436, 195), dtype=np.float32)
        centre = np.s_[75:355, 80:127]
        rows, cols = np.mgrid[centre]
        pitch = np.float64(6.125)
        for ray in ((0., 1.), (-1., 0.), (.6, -.8), (-.8, -.6), (-1.e-20, 1.)):
            expected = np.zeros_like(height[centre])
            for step in CANOPY_RAY_STEPS:
                dx, dy = np.asarray(ray) * ROOTED_SHADOW_SUBDIVISIONS * step
                col, row = int(np.floor(dx)), int(np.floor(dy))
                x, y = float(dx - col), float(dy - row)
                r, c = rows + row, cols + col
                a = (1 - x) * height[r, c] + x * height[r, c + 1]
                b = (1 - x) * height[r + 1, c] + x * height[r + 1, c + 1]
                slope = ((1 - y) * a + y * b - height[centre]) / (step * pitch)
                np.maximum(expected, slope, out=expected)
            actual = rooted_crown_horizon(height, centre, pitch, ray)
            np.testing.assert_array_equal(actual, expected, strict=True)

    def test_orthographic_forest_samples_land_on_the_wgs84_surface(self):
        x, y = np.meshgrid(np.linspace(-100_000, 100_000, 9), np.linspace(-80_000, 80_000, 7))
        for latitude, longitude in ((0, 179.99), (48, -90), (-82, 4), (90, 36)):
            with self.subTest(latitude=latitude):
                projection = Proj(proj="ortho", lat_0=latitude, lon_0=longitude, ellps="WGS84")
                lon, lat = projection(x, y, inverse=True)
                np.testing.assert_allclose(
                    orthographic_ecef(latitude, longitude, x, y), ecef(lat, lon, 0),
                    rtol=0, atol=1e-7,
                )

    def test_earth_pattern_interpolates_all_corners_across_batches(self):
        points = np.random.default_rng(815).uniform(-100, 100, (PATTERN_BATCH + 3, 3))
        lower = np.floor(points)
        offset = points - lower
        weights = offset**2 * (3 - 2 * offset)
        values = []
        for corner in np.ndindex(2, 2, 2):
            weight = np.where(corner, weights, 1 - weights).prod(axis=1)
            values.append(weight * earth_pattern(lower + corner, -7, 1.0))
        expected = np.stack(values, axis=1).sum(axis=1)
        np.testing.assert_array_equal(earth_pattern(points, -7, 1.0), expected)

    def test_earth_pattern_shares_corners_without_sharing_weights(self):
        rng = np.random.default_rng(777)
        cells = rng.integers(-200, 200, size=(600, 3))
        points = np.repeat(cells, 17, axis=0) + rng.random((10200, 3))
        points[::17] = cells
        # Interleave the same points to force independent corner evaluations.
        order = np.arange(len(points)).reshape(-1, 17).T.ravel()
        expected = earth_pattern(points[order], -19, 1.0)
        np.testing.assert_array_equal(earth_pattern(points, -19, 1.0)[order], expected)

    def test_view_nodes_cover_exactly_the_four_quarter_interpolations(self):
        rng = np.random.default_rng(438)
        shape = (13, 17)
        for grid in ((1, 1), (3, 11), (12, 16), (13, 8), shape):
            field = TerrainField(np.zeros((grid[0] + 1, grid[1] + 1, 1)), shape)
            for density in (0., .05, .55, 1.):
                occupied = rng.random(shape) < density
                expected = np.zeros(field.nodes.shape[:2], dtype=bool)
                for row, col in zip(*np.nonzero(occupied)):
                    for y, x in np.ndindex(2, 2):
                        i = int((row + .25 + .5 * y) * grid[0] / shape[0])
                        j = int((col + .25 + .5 * x) * grid[1] / shape[1])
                        expected[i:i + 2, j:j + 2] = True
                np.testing.assert_array_equal(field.required_nodes(occupied), expected)

    def test_changed_sight_lines_reach_all_dependent_quarters(self):
        rng = np.random.default_rng(421)
        shape = (13, 17)
        for grid in ((1, 1), (3, 11), (12, 16), (13, 8), shape):
            nodes = np.zeros((grid[0] + 1, grid[1] + 1, 1), dtype=np.float32)
            previous = nodes.copy()
            nodes[rng.random(nodes.shape) < .15] = 1
            field = TerrainField(nodes, shape)
            expected = np.zeros(shape, dtype=bool)
            for row, col in np.ndindex(shape):
                for y, x in np.ndindex(2, 2):
                    i = int((row + .25 + .5 * y) * grid[0] / shape[0])
                    j = int((col + .25 + .5 * x) * grid[1] / shape[1])
                    expected[row, col] |= nodes[i:i + 2, j:j + 2].any()
            np.testing.assert_array_equal(field.changed_cells(previous), expected)

    def test_mixed_horizon_updates_only_changed_sight_lines(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache = Path(directory.name)
        rng = np.random.default_rng(684)
        shape = (29, 47)
        paths = TerrainField(np.ones((8, 14, 1), dtype=np.float32), shape)
        ground = TerrainField(rng.random((5, 6, 4), dtype=np.float32), shape)
        codes = np.tile(np.array([[1, 2], [2, 1]], dtype=np.uint8), shape)
        codes[::12] = 1
        codes[1::12] = 1
        codes[:4, :4] = 0
        stocking = rng.integers(0, 256, size=codes.shape, dtype=np.uint8)
        woodland = {
            code: WoodlandOptics(.7, rng.random(4), rng.random(4), ratio)
            for code, ratio in ((1, .6), (2, 1.))
        }
        stands = _woodland_cells(codes.reshape(shape[0], 2, shape[1], 2), woodland)

        def draw(directory):
            source = SimpleNamespace(lat=0., lon=0., cover_cache=directory)
            pixels = np.full((*shape, 4), 80, dtype=np.uint8)
            profile = np.zeros_like(pixels)
            with patch.object(horizon_cover, "woodland_view_field", return_value=paths):
                horizon_cover.apply_horizon_closure(
                    pixels, profile, codes, np.zeros(2), np.ones(2), source, woodland, stands,
                    structure=None, stocking=stocking, ground=ground, soil=np.full(4, .4),
                    moss_suitability=.3, stocked_depth=.7, crown_view=object(),
                )
            return pixels, profile

        with np.errstate(invalid="raise", divide="raise"):
            original = draw(cache)
            with patch.object(horizon_cover, "_paint_closure", side_effect=AssertionError):
                np.testing.assert_array_equal(draw(cache), original)
            paths.nodes[3, 7] = 4
            with patch.object(horizon_cover, "_paint_closure", wraps=horizon_cover._paint_closure) as paint:
                moved = draw(cache)
                self.assertLess(paint.call_args.args[7].sum(), stands.sum())
            self.assertFalse(np.array_equal(moved, original))
            np.testing.assert_array_equal(moved, draw(None))
            (record,) = cache.glob("*.npz")
            record.write_bytes(b"broken")
            np.testing.assert_array_equal(draw(cache), moved)
            stocking[:] = 0
            fresh = draw(None)
            self.assertFalse(np.array_equal(fresh, moved))
            np.testing.assert_array_equal(draw(cache), fresh)

    def test_moving_woodland_view_reuses_only_stationary_height_probes(self):
        counts = []

        def heights(xy):
            counts.append(len(xy))
            return 0.03 * xy[:, 0] + 0.04 * xy[:, 1]

        source = SimpleNamespace(lat=0., lon=0., metric=lambda lon, lat: np.column_stack((lon, lat)) * 110000)
        eye = np.array([10., 0., 600.])
        view = CrownView(eye, heights, heights, ("first",))
        mask = np.zeros((303, 77), dtype=bool)
        mask[:, :36] = True
        mask[-1, -1] = True

        def draw(camera):
            counts.clear()
            field = horizon_cover.woodland_view_field(
                source, camera, np.zeros(2), np.array([7700., 30300.]), mask, 1.2,
            )
            return field.nodes, sum(counts)

        with TemporaryDirectory() as directory:
            source.cover_cache = Path(directory)
            first, full = draw(view)
            moved = replace(view, eye=eye + [1000., 20., 80.])
            reused, work = draw(moved)
            fresh, count = draw(replace(moved, habitat_key=None))
            self.assertFalse(np.array_equal(first, fresh))
            np.testing.assert_array_equal(reused, fresh)
            self.assertEqual(full, count)
            self.assertEqual(3 * work, 2 * full)
            changed, count = draw(replace(moved, habitat_key=("second",)))
            np.testing.assert_array_equal(changed, fresh)
            self.assertEqual(count, full)

    def test_sparse_view_probes_preserve_every_occupied_quarter(self):
        source = SimpleNamespace(lat=0., lon=0., metric=lambda lon, lat: np.column_stack((lon, lat)))
        counts = []

        def sample(xy):
            counts.append(len(xy))
            return (xy[:, :1] - 2 * xy[:, 1:])

        args = source, sample, np.zeros(2), np.array([890., 660.]), (19, 23), 57., 1
        full = terrain_field(*args)
        full_count = sum(counts)
        for width in (1, 8):
            counts.clear()
            occupied = np.zeros(full.shape, dtype=bool)
            occupied[:, :width] = True
            occupied[-1, -1] = True
            sparse = terrain_field(*args, occupied=occupied)
            self.assertLess(sum(counts), full_count)
            rows, cols = np.nonzero(occupied)
            np.testing.assert_array_equal(
                sparse.scalar_sampler(len(rows))(rows, cols), full.at_subpixels(rows, cols)[..., 0],
            )

    def test_material_quartets_retain_channel_order_on_non_square_grids(self):
        rows = np.array([0, 3, 3, 4])
        cols = np.array([7, 1, 1, 0])
        nodes = np.arange(4 * 5 * 8, dtype=np.float32).reshape(4, 5, 8)[:, ::-1]
        field = TerrainField(nodes, (5, 8))
        y = (rows[:, None, None] + np.array([0.25, 0.75])[:, None]) * 3 / 5
        x = (cols[:, None, None] + np.array([0.25, 0.75])) * 4 / 8
        coords = np.stack(np.broadcast_arrays(y, x))
        reference = np.stack([
            map_coordinates(channel, coords, order=1) for channel in nodes.transpose(2, 0, 1)
        ], axis=-1)
        all_samples = field.at_subpixels(rows, cols)
        np.testing.assert_allclose(all_samples, reference, atol=2e-5)
        selected = np.array([0, 2, 3, 5, 13, 15])
        np.testing.assert_array_equal(
            field.selected_subpixels(rows, cols, selected), all_samples.reshape(-1, 8)[selected],
        )

    def test_dense_and_sparse_view_paths_match_on_rectangular_grid(self):
        rng = np.random.default_rng(573)
        nodes = rng.random((34, 25, 1), dtype=np.float32)
        field = TerrainField(nodes, (133, 99))
        rows, cols = np.indices(field.shape).reshape(2, -1)
        expected = field.at_subpixels(rows, cols)[..., 0]
        for occupied in (3, len(rows)):
            read = field.scalar_sampler(occupied)
            np.testing.assert_array_equal(read(rows, cols), expected, strict=True)
            np.testing.assert_array_equal(read(rows[::-3], cols[::-3]), expected[::-3], strict=True)

    def test_dense_and_sparse_forest_floors_keep_selected_quarters_in_order(self):
        rng = np.random.default_rng(38)
        rows = np.array([0, 99, 70, 31, 0, 70])
        cols = np.array([48, 0, 12, 28, 48, 12])
        selected = np.array([0, 1, 3, 5, 8, 9, 11, 14, 16, 22, 23])
        for channels, dtype in ((8, np.float32), (4, np.float64)):
            nodes = rng.random((19, 12, channels), dtype=dtype)[:, ::-1]
            field = TerrainField(nodes, (100, 49))
            expected = field.at_subpixels(rows, cols).reshape(-1, channels)[selected]
            for count in (1, 4900):
                read = field.woodland_sampler(count)
                np.testing.assert_array_equal(read(rows, cols, selected), expected, strict=True)

    def test_forest_cell_occupancy_includes_every_corner_on_cropped_grids(self):
        codes = np.arange(16 * 16, dtype=np.uint8).reshape(16, 16)
        subpixels = codes[:, 2:-2].reshape(8, 2, 6, 2)
        for woodland in ({}, {2: None, 7: None, 83: None, 255: None}):
            expected = np.isin(subpixels, tuple(woodland)).any(axis=(1, 3))
            np.testing.assert_array_equal(_woodland_cells(subpixels, woodland), expected)

    def test_cover_weights_and_masks_keep_exact_quarter_texels_on_cropped_tiles(self):
        samples = np.arange(256, dtype=np.uint8).reshape(16, 16)
        for values in (samples, samples >= 125):
            patch = values[:, 2:-2].reshape(8, 2, 6, 2)
            expected = patch.mean(axis=(1, 3), dtype=np.float32)
            np.testing.assert_array_equal(subpixel_mean(patch), expected, strict=True)

    def test_ground_strips_preserve_mixed_quarters_across_row_and_batch_boundaries(self):
        rng = np.random.default_rng(43)
        shape = (69, 173)
        mask = rng.random((shape[0], 2, shape[1], 2)) < 0.5
        fraction = subpixel_mean(mask)
        rows, cols = np.nonzero((fraction > 0) & (fraction < 1))
        for grid, channels in ((shape, 4), ((17, 31), 8)):
            nodes = rng.random((grid[0] + 1, grid[1] + 1, channels), dtype=np.float32)
            field = TerrainField(nodes, shape)
            expected = field.filtered()
            expected[fraction == 0] = 0
            samples = field.at_subpixels(rows, cols)
            expected[rows, cols] = (samples * mask[rows, :, cols, :, None]).mean(axis=(1, 2))
            actual = np.full_like(expected, np.nan)
            for strip, planes, area in horizon_cover.open_ground_strips(field, mask):
                np.testing.assert_array_equal(area, fraction[strip])
                actual[strip] = np.moveaxis(planes, 0, -1)
            np.testing.assert_array_equal(actual, expected)

    def test_ground_cover_averages_visible_area_before_resizing(self):
        source = SimpleNamespace(lat=0., lon=0.)
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), np.array([111319.49, 111132.]))
        evaluated = []

        def sample(xy):
            # A narrow swath occupies one quarter of the cell and misses its midpoint.
            evaluated.extend(map(tuple, xy))
            cover = ((xy[:, 0] < 1.5) & (xy[:, 1] < 1.5)).astype(float)
            empty = np.zeros(len(xy))
            return OpenGroundSample(cover, empty, empty, cover, empty)

        habitat = SimpleNamespace(source=source, sample=sample)
        optics = open_ground_field(habitat, np.zeros(2), np.full(2, 4.), (2, 2), 4).filtered()
        expected = open_ground_optics(sample(np.ones((1, 2))))[0] / 4
        np.testing.assert_allclose(optics, np.broadcast_to(expected, optics.shape), atol=1e-7)
        evaluated.clear()
        fine = open_ground_field(habitat, np.zeros(2), np.full(2, 4.), (2, 2), 2).filtered()
        np.testing.assert_allclose(fine[0, 0], expected, atol=1e-7)
        np.testing.assert_array_equal(fine[1, :], 0)
        np.testing.assert_array_equal(fine[:, 1], 0)
        self.assertEqual(len(evaluated), 9)
        self.assertEqual(len(set(evaluated)), 9)

    def test_ground_nodes_reuse_exact_optics_until_inputs_change(self):
        source = SimpleNamespace(lat=0., lon=0., metric=lambda lon, lat: np.column_stack((lon, lat)) * 110000)
        calls = []

        def sample(xy):
            calls.append(len(xy))
            zero = np.zeros(len(xy))
            plants = (xy[:, 0] > 0).astype(float)
            return OpenGroundSample(plants, zero, zero, plants, zero, minerals=np.zeros((len(xy), 2)))

        habitat = SimpleNamespace(source=source, sample=sample)
        soil = np.array([0.3, 0.2, 0.1, 0.7])
        args = habitat, np.full(2, -500.), np.full(2, 500.), (107, 9), 8.
        expected = open_ground_field(*args, soil=soil)
        with TemporaryDirectory() as directory:
            source.cover_cache = Path(directory)
            habitat.field_key = "initial"
            calls.clear()
            first = open_ground_field(*args, soil=soil)
            self.assertGreater(len(calls), 1)
            calls.clear()
            repeat = open_ground_field(*args, soil=soil)
            self.assertFalse(calls)
            for field in (first, repeat):
                np.testing.assert_array_equal(field.nodes, expected.nodes, strict=True)
            (record,) = source.cover_cache.glob("*.npz")
            record.write_bytes(b"broken")
            np.testing.assert_array_equal(open_ground_field(*args, soil=soil).nodes, expected.nodes)
            self.assertTrue(calls)
            changed = open_ground_field(*args, soil=soil * 0.5)
            self.assertFalse(np.array_equal(changed.nodes, expected.nodes))
            regional = open_ground_field(*args, soil=soil, regional=True)
            self.assertFalse(np.array_equal(regional.nodes, expected.nodes))
            calls.clear()
            habitat.field_key = "updated"
            open_ground_field(*args, soil=soil)
            self.assertTrue(calls)

    def test_filter_preserves_the_substrate_visible_through_openings(self):
        source = SimpleNamespace(lat=0., lon=0.)
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), np.array([111319.49, 111132.]))

        def sample(xy):
            vegetated = (xy[:, 0] < 2).astype(float)
            empty = np.zeros(len(xy))
            minerals = np.column_stack((1 - vegetated, empty))
            return OpenGroundSample(vegetated, empty, empty, vegetated, empty, minerals=minerals)

        habitat = SimpleNamespace(source=source, sample=sample)
        soil = np.array((*SURFACES["ground"][0], SURFACES["ground"][1]))
        rock = np.array((*SURFACES["bare rock"][0], SURFACES["bare rock"][1]))
        closed = open_ground_optics(sample(np.ones((1, 2))))[0]
        field = open_ground_field(habitat, np.zeros(2), np.full(2, 4.), (2, 2), 4, soil=soil).filtered()
        expected = np.r_[closed / 2, ((1 - closed[3]) * soil + rock) / 2]
        np.testing.assert_allclose(field, np.broadcast_to(expected, field.shape), rtol=1e-6)

    def test_generated_litter_is_filtered_with_the_rock_and_soil_shares(self):
        source = SimpleNamespace(lat=0., lon=0., metres=metres_at(0.))
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), source.metres)
        soil = np.array((*SURFACES["ground"][0], SURFACES["ground"][1]**4))
        rock = np.array((*SURFACES["bare rock"][0], SURFACES["bare rock"][1]**4))
        litter = filtered_litter_optics()

        def light(xy):
            return np.where(xy[:, 0] > 2, 0.5, 1.0)

        def sample(xy):
            zero = np.zeros(len(xy))
            minerals = np.column_stack((0.4 * (xy[:, 0] > 2), zero))
            return OpenGroundSample(zero, zero, zero, zero, zero, minerals=minerals, litter=canopy_litter_cover(light(xy)))

        habitat = SimpleNamespace(source=source, sample=sample, canopy_light=light)
        soil_input = np.r_[soil[:3], soil[3]**0.25]
        field = open_ground_field(habitat, np.zeros(2), np.full(2, 4.), (1, 1), 4, soil=soil_input)
        self.assertTrue(field.sampled_litter)
        shaded = 0.6 * (0.25 * soil + 0.75 * litter) + 0.4 * rock
        np.testing.assert_allclose(field.nodes[0, 0, 4:], soil_input)
        np.testing.assert_allclose(field.nodes[0, 1, 4:], np.r_[shaded[:3], shaded[3]**0.25])
        # A fully stocked stand must not add a second litter layer over the
        # mixture prepared from the lit gap and the shaded rocky ground.
        stocking = np.full((1, 2, 2), 255, dtype=np.uint8)
        _, floor, _ = sampled_woodland(
            stocking, np.ones_like(stocking, dtype=bool), WoodlandOptics(0.8, soil, soil, 1.0), 1.0,
            ground=field, pixels=(np.array([0]), np.array([0])), soil=soil_input,
        )
        sampled = (soil_input + np.r_[shaded[:3], shaded[3]**0.25]) / 2
        expected = woodland_floor_optics(np.zeros((1, 4)), np.ones(1), sampled[None], 0., sampled_litter=True)
        np.testing.assert_allclose(floor[:, :3], expected[:, :3])

    def test_habitat_strips_match_linear_samples_at_edges_and_across_strips(self):
        rng = np.random.default_rng(113)
        for height, width in ((35, 68), (7, 12)):
            for dtype in (np.float32, np.float64):
                field = rng.random((12, 23)).astype(dtype)
                y, x = [
                    (np.arange(size) + 0.5) * nodes / size - 0.5
                    for size, nodes in zip((height, width), field.shape, strict=True)
                ]
                expected = map_coordinates(
                    field, np.meshgrid(y, x, indexing="ij"), order=1, mode="nearest",
                )
                vertical = _habitat_axis(height, len(field))
                horizontal = _habitat_axis(width, field.shape[1])
                actual = np.vstack([
                    _habitat_strip(field, horizontal, vertical, slice(i, i + 16))
                    for i in range(0, height, 16)
                ])
                np.testing.assert_array_equal(actual, expected, strict=True)

    def test_support_strips_include_holes_horizontal_edges_and_the_last_partial_strip(self):
        east = np.arange(-20., 21.)
        north = np.arange(-16., 19.)
        ground = shapely.box(-17, -15, 14, 16) - shapely.box(-11, -8, 9, 8)
        ground = ground.union(shapely.Polygon([(15, -16), (19, 18), (20, 14)]))
        check = horizon_cover._support_columns(ground, east, north, 16)
        occupied = shapely.intersects_xy(ground, east, north[:, None])
        for first in range(0, len(north), 16):
            shared = ~check[first // 16]
            self.assertTrue(shared.any())
            self.assertTrue((occupied[first:first + 16, shared] == occupied[first, shared]).all())
        self.assertTrue(check[1, east == -11].item())
        self.assertTrue(check[2, east == 0].item())

    def test_water_mask_preserves_species_and_stocking_across_strip_densities(self):
        source = SimpleNamespace(lat=45, lon=10)
        habitat = WoodlandSample(
            np.array([[0.8, 0.95], [0.9, 0.85]]), np.array([[0.1, 0.6], [0.75, 0.35]]),
        )
        shape = (19, 103)
        water = COVER_CODES["water"]

        def sample(mask):
            codes = np.where(mask, water, 0).astype(np.uint8)
            stocking = horizon_cover._woodland_pixels(
                codes, source, habitat, np.full(2, -800.), np.full(2, 800.), 80, None, 17,
            )
            return codes, stocking

        row, col = np.indices(shape)
        species, density = sample(np.zeros(shape, dtype=bool))
        self.assertTrue(density.all())
        for mask in ((col + row) % 23 == 0, (col + row) % 7 != 0):
            codes, stocking = sample(mask)
            np.testing.assert_array_equal(codes, np.where(mask, water, species))
            np.testing.assert_array_equal(stocking, np.where(mask, 0, density))

    def test_edge_and_species_ranks_keep_their_distinct_quarter_order(self):
        source = SimpleNamespace(lat=45, lon=10)
        habitat = SimpleNamespace(sample=lambda lat, lon: WoodlandSample(
            np.full_like(lat, 0.9), np.full_like(lat, 0.75),
        ))
        codes, _ = rasterize_samples(
            [], np.full(2, -800.), np.full(2, 800.), (20, 20), source=source, atlas=None,
            woodland_stands=(), woodland_openings=None, woodland_habitat=habitat,
            woodland_support=WoodlandSupport(shapely.Polygon(), 800),
        )
        row, col = np.indices(codes.shape)
        edge = 800 - np.maximum(abs(col - 19.5), abs(row - 19.5)) * 40
        resolved = edge > np.array([[40, 280], [200, 120]])[row % 2, col % 2]
        broadleaf = (row % 2 == 1) & (col % 2 == 0)
        expected = np.where(
            broadleaf, COVER_CODES["wood with broadleaf"], COVER_CODES["wood with evergreen conifer"],
        )
        np.testing.assert_array_equal(codes, np.where(resolved, 0, expected))

    def test_both_cover_maps_preserve_openings_in_the_rooted_woodland_footprint(self):
        source = SimpleNamespace(lat=45, lon=-85)
        habitat = SimpleNamespace(sample=lambda lat, lon: SimpleNamespace(
            score=np.full_like(lat, 0.9), conifer_share=np.full_like(lat, 0.5),
        ))
        reach = 1000
        stand = shapely.box(-reach, -reach, reach, reach).difference(
            shapely.box(-68, -650, 68, 650)
        )
        water = (COVER_CODES["water"], shapely.box(270, 270, 430, 430))
        extent = np.array([[-1600, -1600], [1600, 1600]])
        conifer = COVER_CODES["wood with evergreen conifer"]
        broadleaf = COVER_CODES["wood with broadleaf"]
        for regional in (False, True):
            with self.subTest(regional=regional):
                codes, _ = rasterize_samples(
                    [water], *extent, (160, 160), source=source, atlas=None,
                    woodland_stands=(), woodland_openings=None, subpixels=regional,
                    woodland_habitat=habitat, woodland_support=WoodlandSupport(stand, reach),
                )
                np.testing.assert_array_equal(codes[120:200, 156:164], 0)
                np.testing.assert_array_equal(codes[188:202, 188:202], COVER_CODES["water"])
                self.assertEqual(set(np.unique(codes[140:148, 125:133])), {conifer, broadleaf})
                self.assertEqual(set(np.unique(codes[280:288, 280:288])), {conifer, broadleaf})

    def test_woodland_rasters_reuse_only_matching_habitat_and_geometry(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache = Path(directory.name)
        source = SimpleNamespace(lat=45., lon=10., metres=np.array([78800., 111132.]))
        lower, upper = np.array([[-1600., -800.], [1600., 800.]])
        woods = shapely.box(-600, -600, 600, 600)
        opening = shapely.box(-100, -400, 100, 400)

        def draw(*, score=0.9, conifer=0.4, stand=woods, seed=5, water=(), directory=cache):
            source.cover_cache = directory
            habitat = SimpleNamespace(sample=lambda lat, lon: WoodlandSample(
                np.full_like(lat, score), np.full_like(lat, conifer),
            ))
            return rasterize_samples(
                water, lower, upper, (120, 75), source=source, atlas=None,
                woodland_stands=(), woodland_openings=None, woodland_habitat=habitat,
                woodland_support=WoodlandSupport(stand, 600), seed=seed,
            )

        expected = draw(directory=None)
        np.testing.assert_array_equal(draw(), expected)
        with patch("outshine.terrain.horizon_cover._woodland_pixels", side_effect=AssertionError):
            np.testing.assert_array_equal(draw(), expected)
        (slot,) = cache.glob("*.npz")
        slot.write_bytes(b"broken")
        np.testing.assert_array_equal(draw(), expected)
        for change in (
            {"score": 0.3}, {"conifer": 1.}, {"stand": woods - opening},
            {"seed": 41}, {"water": [(COVER_CODES["water"], opening)]},
        ):
            updated = draw(**change)
            np.testing.assert_array_equal(updated, draw(directory=None, **change))
            self.assertFalse(np.array_equal(updated, expected))

        source.cover_cache = cache
        codes, _ = expected
        contrast = vegetation_contrast(codes, source, lower, 10., 5, 0.)
        with patch("outshine.terrain.horizon_cover.patch_density", side_effect=AssertionError):
            np.testing.assert_array_equal(vegetation_contrast(codes, source, lower, 10., 5, 0.), contrast)
        self.assertFalse(np.array_equal(vegetation_contrast(codes, source, lower, 11., 5, 0.), contrast))

    def test_generated_woodland_respects_water_and_ignores_mapped_cover(self):
        source = SimpleNamespace(lat=45, lon=-85)
        water = (COVER_CODES["water"], shapely.box(-200, -200, 200, 200))
        mapped = (COVER_CODES["wood"], shapely.box(-4000, -4000, 4000, 4000))

        def sample(lat, lon):
            # Eastern ground is wet enough for mixed woodland.
            return SimpleNamespace(score=np.where(lon > -85, 0.9, 0.1), conifer_share=np.full_like(lat, 0.5))

        habitat = SimpleNamespace(sample=sample)
        kwargs = {
            "source": source, "atlas": None, "woodland_stands": (), "woodland_openings": None,
            "woodland_habitat": habitat,
        }
        extent = np.array([[-4000, -4000], [4000, 4000]])
        first, _ = rasterize_samples([water], *extent, (48, 48), **kwargs)
        second, _ = rasterize_samples([water, mapped], *extent, (48, 48), **kwargs)
        np.testing.assert_array_equal(first, second)
        self.assertEqual(first[48, 48], COVER_CODES["water"])
        np.testing.assert_array_equal(first[:, :28], 0)
        self.assertEqual(set(np.unique(first[:, 68:])), {
            COVER_CODES["wood with evergreen conifer"], COVER_CODES["wood with broadleaf"],
        })

    def test_woodland_potential_rechecks_water_and_binds_environment(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        source = SimpleNamespace(lat=45., lon=10., cover_cache=Path(directory.name))
        dem = SimpleNamespace(detail=None, receipts={(5, 2, 3): {"sha256": "first"}})
        climate = SimpleNamespace(digest="climate", surface_digest="surface")
        substrate = SimpleNamespace(elevation=dem, seed=4)
        wet = np.zeros(16512, dtype=bool)
        habitat = WoodlandHabitat(
            dem, climate, 31, lambda lat, lon: wet, substrate, field_source=source,
        )
        lat = np.linspace(44., 46., len(wet)).reshape(-1, 128)
        lon = np.full_like(lat, 10.)

        def potential(y, x):
            return y / 50, x / 20

        with patch.object(WoodlandHabitat, "_potential", side_effect=potential) as probes:
            wet[0] = True
            initial = habitat.sample(lat, lon)
            self.assertEqual(probes.call_count, 2)
            self.assertEqual(initial.score[0, 0], 0)
            wet[0], wet[-1] = False, True
            replay = habitat.sample(lat, lon)
            self.assertEqual(probes.call_count, 2)
            for values, expected in zip(replay, potential(lat, lon), strict=True):
                expected.flat[-1] = 0
                np.testing.assert_array_equal(values, expected)
            for change in (
                lambda: dem.receipts[(5, 2, 3)].update(sha256="second"),
                lambda: setattr(climate, "digest", "new climate"),
                lambda: setattr(climate, "surface_digest", "new surface"),
                lambda: setattr(substrate, "seed", 5),
                lambda: lon.fill(11.),
            ):
                change()
                probes.reset_mock()
                habitat.sample(lat, lon)
                self.assertTrue(probes.called)
            probes.reset_mock()
            replace(habitat, seed=32).sample(lat, lon)
            self.assertTrue(probes.called)
            dem.detail = object()
            probes.reset_mock()
            habitat.sample(lat, lon)
            self.assertTrue(probes.called)

    def test_woodland_field_tracks_weather_and_periodic_longitude(self):
        heights = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **_: (np.full(lat.shape, 90.0), None),
        )
        wet = woodland_weather(lambda *_, **__: SimpleNamespace(
            water=SimpleNamespace(deficit_mm=160.0, deficit_fraction=0.2, growing_use_mm=500.0),
            growing_temperature=16.0, thermal_days=160.0,
        ))
        dry = woodland_weather(lambda *_, **__: SimpleNamespace(
            water=SimpleNamespace(deficit_mm=900.0, deficit_fraction=0.8, growing_use_mm=220.0),
            growing_temperature=16.0, thermal_days=160.0,
        ))
        wet_woodland, dry_woodland = (WoodlandHabitat(heights, normals, 71) for normals in (wet, dry))
        lat = np.linspace(43.98, 44.02, 160)
        lon = np.full(len(lat), 179.996)
        expected = wet_woodland.sample(lat, lon).score
        np.testing.assert_allclose(expected, wet_woodland.sample(lat, lon - 360).score, atol=1e-10)
        self.assertGreater(expected.max(), WOODLAND_THRESHOLD)
        self.assertLess(dry_woodland.sample(lat, lon).score.max(), WOODLAND_THRESHOLD)
        density, grid_density = [], []
        for anchor in ((179.99, 43.99), (-179.99, 44.01)):
            metres = np.array([80000., 111132.])
            source = SimpleNamespace(lon=anchor[0], lat=anchor[1], metres=metres)
            xy = local_metric(lon, lat, anchor, metres)
            density.append(wet_woodland.establishment(source, xy))
            grid_density.append(wet_woodland.grid_establishment(source, xy))
        self.assertGreater(np.ptp(density[0]), 0.1)
        np.testing.assert_allclose(*density, atol=1e-9)
        np.testing.assert_allclose(*grid_density, atol=1e-9)

    def test_woodland_samples_only_contributing_corners_of_each_triangle(self):
        habitat = WoodlandHabitat(None, None, 71)
        scale = WOODLAND_CELLS_PER_DEGREE
        frame = SimpleNamespace(lon=0., lat=0., metres=np.full(2, scale))
        xy = np.array([
            [-1., -1.], [0.5, 0.5], [0.5, 0.5], [2.75, 0.25], [0.25, 2.75], [4., 0.5],
        ])
        corners = [
            (-1, -1), (0, 0), (1, 1), (2, 0), (3, 0), (3, 1),
            (0, 2), (0, 3), (1, 3), (4, 0), (4, 1),
        ]
        scores = dict(zip(corners, (0., .58, .62, .60, .62, .66, .60, .58, .64, .64, .66), strict=True))

        def sample(lat, lon):
            keys = list(zip(lon * scale, lat * scale, strict=True))
            self.assertEqual(keys, sorted(corners))
            return WoodlandSample(np.array([scores[key] for key in keys]), np.zeros_like(lat))

        with (
            patch.object(WoodlandHabitat, "sample", side_effect=sample) as probes,
            patch("outshine.vegetation.woodland_habitat.woodland_stocking", return_value=1.) as stock,
        ):
            actual = habitat.grid_establishment(frame, xy)
            self.assertEqual(habitat.grid_establishment(frame, xy[:0]).shape, (0,))
        probes.assert_called_once()
        stock.assert_called_once()
        np.testing.assert_array_equal(stock.call_args.args[0], xy[1:, 1] / scale)
        expected = woodland_establishment(np.array([0., .60, .60, .625, .60, .65]))
        np.testing.assert_allclose(actual, expected, atol=1e-14)

    def test_establishment_retains_stands_where_heat_water_and_rooting_support_them(self):
        lat, lon = np.meshgrid(np.linspace(43.95, 44.05, 61), np.linspace(10.0, 10.1, 61))
        heights = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **_: (np.full(lat.shape, 90.0), None),
        )
        # From favourably warm woodland into a cold region with the same moisture.
        climate = woodland_weather(lambda lat, *_, **__: SimpleNamespace(
            water=SimpleNamespace(deficit_mm=160.0, deficit_fraction=0.2, growing_use_mm=500.0),
            growing_temperature=np.clip(14 - 200 * (lat - 43.98), 6, 14),
            thermal_days=160.0,
        ))
        for seed in (71, 833, 2017):
            with self.subTest(seed=seed):
                scores = WoodlandHabitat(heights, climate, seed).sample(lat, lon).score
                self.assertGreater(scores[lat < 43.98].min(), WOODLAND_THRESHOLD)
                self.assertTrue((scores[lat > 44.03] == 0).all())
                self.assertTrue((scores[(lat >= 44.01) & (lat <= 44.015)] < WOODLAND_THRESHOLD).any())

    def test_woodland_distinguishes_flat_land_from_water_and_missing_ground(self):
        heights = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **_: (np.where(lon > 10.02, np.nan, 0.0), None),
        )
        climate = woodland_weather(lambda *_, **__: SimpleNamespace(
            water=SimpleNamespace(deficit_mm=100.0, deficit_fraction=0.1, growing_use_mm=500.0),
            growing_temperature=16.0, thermal_days=160.0,
        ))
        wet = lambda lat, lon: lon < 9.99
        habitat = WoodlandHabitat(heights, climate, 71, water_at=wet)
        actual = habitat.sample(44.0, np.array([10.0, 9.98, 10.04]))
        self.assertGreater(actual.score[0], WOODLAND_THRESHOLD)
        np.testing.assert_array_equal(actual.score[1:], 0)

    def test_rocky_woodland_can_retain_crowns_when_the_smaller_store_meets_demand(self):
        heights = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **_: (np.full(lat.shape, 340.0), None),
        )
        stores = []

        def root_zone(*args, capacity_mm, **kwargs):
            stores.append(capacity_mm)
            return SimpleNamespace(
                water=SimpleNamespace(deficit_mm=100.0, deficit_fraction=0.12, growing_use_mm=400.0),
                growing_temperature=16.0, thermal_days=160.0,
            )

        bedrock = SimpleNamespace(sample=lambda lat, lon: np.tile((1.0, 0.0), (len(lat), 1)))
        soil, rock = (
            WoodlandHabitat(heights, woodland_weather(root_zone), 71, substrate=substrate).sample(44.0, 10.0)
            for substrate in (None, bedrock)
        )
        self.assertLess(stores[1][0], stores[0][0])
        self.assertGreater(soil.score, WOODLAND_THRESHOLD)
        np.testing.assert_array_equal(rock.score, soil.score)

    def test_woodland_keeps_rocky_crests_open_beside_sheltered_hollows(self):
        latitude, longitude = 44.0, 10.0
        east, north = metres_at(latitude)

        def heights(lat, lon, **_):
            x = (lon - longitude) * east
            return 375 + 85 * np.cos(x / 130), None

        def root_zone(*_, capacity_mm, infiltration, **__):
            self.assertTrue(np.all(capacity_mm > 0))
            self.assertTrue(np.all(infiltration > 0))
            return SimpleNamespace(
                water=SimpleNamespace(deficit_mm=100.0, deficit_fraction=0.12, growing_use_mm=400.0),
                growing_temperature=16.0, thermal_days=160.0,
            )

        substrate = SimpleNamespace(sample=lambda lat, lon: np.tile((0.70, 0.10), (len(lat), 1)))
        habitat = WoodlandHabitat(
            SimpleNamespace(sample_with_zoom=heights), woodland_weather(root_zone), 71,
            substrate=substrate,
        )
        frame = SimpleNamespace(lon=longitude, lat=latitude, metres=np.array([east, north]))
        xy = np.array([[0.0, 0.0], [130 * np.pi, 0.0]])
        score = habitat.sample(latitude, longitude + xy[:, 0] / east).score
        self.assertLess(score[0], WOODLAND_THRESHOLD)
        self.assertGreater(score[1], WOODLAND_THRESHOLD)
        self.assertEqual(habitat.establishment(frame, xy)[0], 0)
        self.assertEqual(habitat.grid_establishment(frame, xy)[0], 0)
        self.assertGreater(habitat.grid_establishment(frame, xy)[1], 0.1)
        footprint = habitat.footprint(frame, 600)
        np.testing.assert_array_equal(shapely.intersects_xy(footprint, *xy.T), [False, True])

    def test_woodland_runs_preserve_interpolated_holes_and_diagonal_contacts(self):
        # A complete row, separated runs, a hole and two cells meeting at a corner.
        score = np.array([
            [1, 1, 1, 1, 1, 1, 1, 1],
            [1, 1, 1, 1, 1, 1, 1, 1],
            [1, 1, -2, 1, 1, 0, 1, 1],
            [1, 1, 1, 1, 1, -1, 1, 1],
            [-1, -1, -1, -1, -1, 1, -1, -1],
            [-1, -1, -1, -1, 1, -1, -1, -1],
        ])
        rows, width = score.shape
        y, x = np.indices(score.shape)
        xy = np.column_stack((x.ravel() * 2.1234, y.ravel() * 3.4567))
        sw = np.arange(rows * width).reshape(score.shape)[:-1, :-1].ravel()
        faces = np.concatenate([sw[:, None] + offsets for offsets in (
            [0, 1, width + 1], [0, width + 1, width],
        )])
        # Exercise both matching fringe edges and cuts collapsing on the millimetre grid.
        for values in (
            score, -score, np.where((x + y) % 2, 1, -1),
            np.where(score == 0, .5, score), np.where(score == 0, 1e-8, score),
        ):
            with self.subTest(field=values.tolist()):
                vertices, clipped = clip_triangles(xy, faces, values.ravel())
                vertices = np.rint(vertices * 1000) / 1000
                expected = shapely.union_all(shapely.polygons(vertices[clipped]), grid_size=0.001)
                actual = woodland_footprint(xy, values.ravel(), width)
                self.assertTrue(actual.equals(expected))

    def test_stand_ground_light_preserves_gaps_and_uses_the_crown_model_beyond_coverage(self):
        # A sparse line of resolved trees crosses the open side of the stand.
        xy = np.column_stack((np.full(15, -30.), np.linspace(-35., 35., 15)))
        crowns = CanopyLight(((xy, 4., 11., 1.8),))
        stocked = mean_canopy_transmission(0.01, 4., 11., 1.8)
        self.assertGreater(stocked, 0.35)
        self.assertLess(stocked, 0.65)
        light = StandGroundLight(
            crowns, shapely.box(-800, -500, 800, 500),
            lambda points: np.clip((points[:, 0] + 1050) / 100, 0, 1), stocked,
        )
        points = np.array([[-30., 0.], [35., 0.], [-1000., 0.], [1000., 0.], [-1100., 0.]])
        actual = light(points)
        np.testing.assert_allclose(actual[:2], crowns(points[:2]))
        self.assertLess(actual[0], actual[1])
        np.testing.assert_allclose(actual[2:], [np.sqrt(stocked), stocked, 1.])
        edge = 800 - crowns.reach
        np.testing.assert_allclose(light(np.array([[edge - 1., 0.], [edge + 1., 0.]])), stocked, atol=2e-5)

    def test_generated_canopy_thins_toward_open_ground_in_both_cover_maps(self):
        source = SimpleNamespace(lat=0., lon=0., metres=np.array([111319.49, 111132.]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)

        def sample(lat, lon):
            # From unsuitable ground through a sparse margin to fully stocked woodland.
            score = 0.54 + 0.16 * (111319.49 * lon - 6000.) / 3000.
            return SimpleNamespace(score=score, conifer_share=np.zeros_like(lat))

        lake = shapely.box(7270, -210, 7550, 210)
        cover = rasterize_cover(
            [(COVER_CODES["water"], lake)], (6000, -600, 9000, 600),
            size=100, source=source, vegetation_prior=prior, focal=300,
            woodland_habitat=SimpleNamespace(sample=sample),
        )
        for profile in (cover.woodland_profile, cover.regional.woodland_profile):
            np.testing.assert_array_equal(profile[28:32, 3:8, 0], 0)
            margin = profile[28:32, 27:32, 0].mean()
            interior = profile[28:32, 80:85, 0].mean()
            self.assertGreater(margin, 0)
            self.assertGreater(interior, 3 * margin)
            np.testing.assert_array_equal(profile[48:52, 45:50, 0], 0)

    def test_crown_gaps_are_averaged_in_optical_space(self):
        # The same average stem density gives different projected cover when
        # trees share half a texel and the other half is open.
        clustered = np.array([[[255, 255], [0, 0]]], dtype=np.uint8)
        uniform = np.full_like(clustered, 128)
        stand = np.ones_like(clustered, dtype=bool)
        material = np.array([0.1, 0.2, 0.05, 0.8**4])
        optics = WoodlandOptics(0.8, material, material, 1.0)
        canopy, _, _ = sampled_woodland(clustered, stand, optics, 1.0)
        continuous, _, _ = sampled_woodland(uniform, stand, optics, 1.0)
        np.testing.assert_allclose(canopy, [0.4])
        self.assertGreater(continuous[0], canopy[0])
        partial, _, _ = sampled_woodland(clustered, stand, optics, 0.5)
        np.testing.assert_allclose(partial, [0.5 * (1 - np.sqrt(0.2))])
        stand[:, 1] = False
        occupied, _, _ = sampled_woodland(clustered, stand, optics, 1.0)
        np.testing.assert_allclose(occupied, [0.8])

    def test_rooted_crown_field_preserves_projected_area_and_feathers_its_support(self):
        coverage = shapely.box(-600, -600, 600, 600)
        roots = np.array([[11., 8.], [35., -17.], [54., 0.]])
        areas = np.array([14., 12., 27.])
        field = CrownPlan(roots, areas).cover(coverage)
        step = 0.5
        x, y = np.meshgrid(np.arange(-30, 90, step), np.arange(-55, 45, step))
        depth, _ = field.samples(np.stack((x, y), axis=-1))
        self.assertAlmostEqual(
            depth.sum() * step**2, areas.sum(), places=4,
        )
        depth, support = field.samples(np.array([[11., 8.], [250., 0.], [450., 0.], [630., 0.]]))
        self.assertGreater(depth[0], 0)
        np.testing.assert_array_equal(depth[1:], 0)
        np.testing.assert_array_equal(support[:2], 1)
        self.assertGreater(support[2], 0)
        self.assertLess(support[2], 1)
        self.assertEqual(support[3], 0)

    def test_rooted_quarters_skip_other_species_and_keep_known_gaps(self):
        roots = np.array([[1., 1.], [12., -3.]])
        field = CrownPlan(roots, np.array([20., 32.])).cover(shapely.box(-600, -600, 600, 600))
        lower, pitch = np.array([-3., -3.]), np.array([12., 12.])
        rows, cols = np.zeros(3, dtype=int), np.array([0, 37, 80])
        mask = np.array([[[True, False], [False, True]]] * 3)
        points = np.array([[[[0., 0.], [6., 0.]], [[0., 6.], [6., 6.]]]])
        xy = points + np.column_stack((cols * 12., rows * 12.))[:, None, None, :]
        expected = field.samples(xy)
        with patch.object(field.plan, "moments", wraps=field.plan.moments) as moments:
            actual = field.subpixels(rows, cols, lower, pitch, mask=mask)
        self.assertEqual(len(moments.call_args.args[0]), 4)
        for values, reference in zip(actual, expected, strict=True):
            np.testing.assert_allclose(values, np.where(mask, reference, 0))

    def test_crown_support_raster_preserves_holes_and_fringe(self):
        coverage = shapely.box(-1900, -1800, 1850, 2100).difference(shapely.box(-180, 220, 22, 345))
        support = CrownPlan(np.zeros((1, 2)), np.ones(1)).cover(coverage).support
        x = np.arange(577) * 10. - 2400
        y = np.arange(513) * 10. - 2300
        points = np.stack(np.meshgrid(x, y), axis=-1)
        expected = support.weights(points.reshape(-1, 2)).reshape(len(y), len(x))
        with patch.object(shapely, "intersects_xy", wraps=shapely.intersects_xy) as sample:
            actual = support.grid_weights(x, y)
        np.testing.assert_array_equal(actual, expected, strict=True)
        queries = sum(np.broadcast(*call.args[1:]).size for call in sample.call_args_list)
        self.assertLess(queries, expected.size // 4)

    def test_crown_fringe_matches_full_boundary_at_turns_and_separate_stands(self):
        first = shapely.Polygon([(0, 0), (850, -220), (850, -220), (780, 1120), (0, 760)])
        coverage = shapely.MultiPolygon([first, shapely.box(1600, -100, 2400, 700)])
        support = CrownPlan(np.zeros((1, 2)), np.ones(1)).cover(coverage).support
        xy = np.random.default_rng(107).uniform((-50, -300), (2500, 1200), (8192, 2))
        xy[:3] = [(850, -220), (780, 1120), (1600, -100)]
        with patch.object(support, "segments", None):
            expected = support.weights(xy)
        with patch.object(shapely, "distance", side_effect=AssertionError):
            # Each local block has few relevant segments despite the other stand.
            actual = np.empty_like(expected)
            for selected in (xy[:, 0] < 1100, xy[:, 0] >= 1100):
                actual[selected] = support.weights(xy[selected])
        np.testing.assert_array_equal(actual, expected, strict=True)

    def test_dense_crown_grid_matches_point_queries_at_holes_and_edges(self):
        rng = np.random.default_rng(395)
        roots = rng.uniform(-350, 350, (1400, 2))
        plan = CrownPlan(roots, rng.uniform(10, 80, len(roots)))
        coverage = shapely.box(-260, -410, 460, 410).difference(shapely.box(45, -33, 90, 93))
        field = plan.cover(coverage)
        origin = np.array([-316.2, -286.3])
        shape = 52, 64
        rows, cols = np.indices(shape).reshape(2, -1)
        mask = rng.random((len(rows), 2, 2)) > .25
        for step, count, dense in (
            ((12., 12.), mask.sum(), True),
            ((13.6, 13.6), mask.sum(), True),
            ((12., 12.), 2, False),
            ((12., 15.), mask.sum(), False),
            ((2., 2.), mask.sum(), False),
        ):
            pitch = np.array(step)
            with patch.object(plan, "grid_moments", wraps=plan.grid_moments) as scatter:
                read = _rooted_sampler(field, origin, pitch, shape, count)
                depth, weight = read(rows, cols, mask)
                self.assertEqual(scatter.call_count, int(dense))
            expected, support = field.subpixels(rows, cols, origin, pitch, mask=mask)
            np.testing.assert_array_equal(weight[mask], support[mask])
            np.testing.assert_allclose((depth * weight)[mask], (expected * support)[mask], atol=1e-12, rtol=1e-12)

    def test_mixed_quarters_only_project_their_own_species_across_batches(self):
        # Exercise every nonempty combination of the four quarters.
        mask = (np.arange(1, 16)[:, None] & (1 << np.arange(4))).reshape(-1, 2, 2) > 0
        rng = np.random.default_rng(104)
        stocking = rng.integers(0, 256, size=mask.shape, dtype=np.uint8)
        transfer = np.linspace(.25, .97, len(mask))
        depth = rng.random(mask.shape)
        support = rng.random(mask.shape, dtype=np.float32)
        view = rng.uniform(1, 4, mask.shape)
        optics = WoodlandOptics(.8, np.ones(4), np.zeros(4), .7)
        field = TerrainField(rng.random((6, 4, 4)), (5, 3))
        pixels = np.unravel_index(np.arange(len(mask)), field.shape)
        soil = np.array([.2, .1, .05, .75])
        density = stocking / np.float32(255)
        residual = (1 - support) * (density * .4 * transfer[:, None, None]) + support * depth
        vertical = -np.expm1(-residual * optics.area_ratio)
        gap = np.where(mask, 1 + np.expm1(-residual * optics.area_ratio * view), 0)
        visible = gap.sum(axis=(1, 2))
        count = mask.sum(axis=(1, 2))
        samples = field.at_subpixels(*pixels).reshape(-1, 4)
        floor = woodland_floor_optics(samples, density.ravel(), soil, .3).reshape(*mask.shape, 4)
        expected = (
            1 - visible / count,
            (floor * gap[..., None]).sum(axis=(1, 2)) / visible[:, None],
            np.where(mask, vertical, 0).sum(axis=(1, 2)) / count,
        )
        # The other species' quarters would overflow if projected.
        view[~mask] = -1e20
        with patch("outshine.terrain.horizon_cover.SUBPIXEL_BATCH", 4), np.errstate(over="raise"):
            actual = sampled_woodland(
                stocking, mask, optics, transfer, ground=field, pixels=pixels, soil=soil,
                moss_suitability=.3, rooted=(depth, support), rooted_is_omitted=True,
                stocked_depth=.4, view_path=view,
            )
        for result, reference in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(result, reference)

    def test_single_precision_coverage_keeps_the_original_quarter_sum(self):
        stocking = np.arange(32, dtype=np.uint8).reshape(8, 2, 2)
        mask = stocking % 3 != 0
        optics = WoodlandOptics(.8, np.ones(4), np.zeros(4), .75)
        transfer = np.linspace(.1, .9, 8, dtype=np.float32)
        density = stocking / np.float32(255)
        canopy = -np.expm1(-density * .5 * transfer[:, None, None] * optics.area_ratio)
        expected = 1 - np.where(mask, 1 - canopy, 0).sum(axis=(1, 2)) / mask.sum(axis=(1, 2))
        covered, _, nadir = sampled_woodland(stocking, mask, optics, transfer, stocked_depth=.5)
        np.testing.assert_array_equal(covered, expected)
        np.testing.assert_array_equal(nadir, expected)

    def test_mean_stand_has_the_same_cover_on_both_sides_of_the_source_limit(self):
        full_depth = ordinary_crown_depth()
        stocking = np.full((3, 2, 2), 160, dtype=np.uint8)
        depth = np.full(stocking.shape, full_depth * 160 / 255)
        support = np.broadcast_to(np.array([0., 0.5, 1.])[:, None, None], stocking.shape)
        optics = WoodlandOptics(np.ones(4), np.zeros(4), 0.85, 0.65)
        canopy, _, _ = sampled_woodland(
            stocking, stocking > 0, optics, 0.6, rooted=(depth, support), stocked_depth=full_depth,
        )
        np.testing.assert_allclose(canopy, -np.expm1(-depth[0, 0, 0] * 0.6 * optics.area_ratio))

    def test_both_cover_maps_keep_gaps_in_a_known_root_plan(self):
        source = SimpleNamespace(lat=0., lon=0., metres=metres_at(0.))
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), source.metres)
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        bounds = (6900., -700., 8300., 700.)
        woodland = SimpleNamespace(sample=lambda lat, lon: SimpleNamespace(
            score=np.full(lat.shape, 0.8), conifer_share=np.zeros(lat.shape),
        ))
        coverage = shapely.box(6800, -680, 8050, 680)
        xy = np.array([[x, y] for x in range(7150, 7320, 7) for y in range(-90, 90, 7)], dtype=float)
        field = CrownPlan(xy, np.full(len(xy), 38.)).cover(coverage)
        cover = rasterize_cover(
            [], bounds, size=100, source=source, vegetation_prior=prior, focal=650,
            woodland_habitat=woodland, rooted_cover=field,
        )
        for profile in (cover.woodland_profile, cover.regional.woodland_profile):
            with self.subTest(shape=profile.shape):
                self.assertGreater(profile[50, 23, 0], 40)  # Rooted grove.
                self.assertEqual(profile[50, 49, 0], 0)    # Known gap inside the stand.
                self.assertGreater(profile[50, 93, 0], 40)  # Habitat field beyond root coverage.

    def test_woodland_channels_resolve_partial_and_closed_sward_before_roughness(self):
        soil = np.array([.16, .10, .06, .8])
        rock = np.array([.34, .30, .27, .9])
        density = np.array([.25, .5, .75], dtype=np.float32)
        for dtype in (np.float32, np.float64):
            sward = np.zeros((3, 4), dtype=dtype)
            sward[:, 3] = [0, .75, 1 - 5e-7]
            samples = np.column_stack((sward, (1 - sward[:, 3:]) * rock.astype(dtype)))
            samples.flags.writeable = False
            resolved = np.vstack((rock.astype(dtype), rock.astype(dtype), soil))
            for litter in (False, True):
                with self.subTest(dtype=dtype, litter=litter), np.errstate(divide="raise", invalid="raise"):
                    expected = woodland_floor_optics(sward, density, resolved, .3, sampled_litter=litter)
                    actual = woodland_floor_optics(samples, density, soil, .3, sampled_litter=litter)
                    np.testing.assert_array_equal(actual, expected)

    def test_woodland_floors_keep_grass_and_minerals_in_their_own_canopy_gaps(self):
        soil = np.array([0.16, 0.10, 0.06, 0.8])
        rock = np.array([0.34, 0.30, 0.27, 0.9])
        grass = np.array([0.05, 0.42, 0.04, 1.0])
        optics = WoodlandOptics(0.8, soil, soil, 0.9)
        empty = np.zeros(4)
        nodes = np.array([[np.r_[grass, empty], np.r_[empty, rock]]] * 2)
        field = TerrainField(nodes, (1, 1))
        stocking = np.array([[[0, 255], [0, 255]]], dtype=np.uint8)
        mask = np.ones_like(stocking, dtype=bool)
        transfer = 0.6
        gap = (1 - optics.closure)**(transfer * optics.area_ratio)
        density = np.array([0., 1.])

        def project(field):
            canopy, floor, _ = sampled_woodland(
                stocking, mask, optics, transfer, ground=field, pixels=(np.array([0]), np.array([0])),
                soil=soil,
            )
            np.testing.assert_allclose(canopy, [(1 - gap) / 2])
            return floor[0]

        retained_grass = project(field)
        sward = np.array([0.75, 0.25])[:, None] * grass
        expected = woodland_floor_optics(sward, density, np.tile(rock, (2, 1)), 0.)
        np.testing.assert_allclose(retained_grass, (expected[0] + gap * expected[1]) / (1 + gap))

        flipped = TerrainField(nodes[:, ::-1], (1, 1))
        np.testing.assert_array_equal(field.filtered(), flipped.filtered())
        self.assertGreater(retained_grass[1], project(flipped)[1])

    def test_regional_and_horizon_material_show_grass_in_the_same_gaps(self):
        source = SimpleNamespace(lat=0., lon=0., metres=metres_at(0.))
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), source.metres)
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        size = 5
        bounds = (8000, -1000, 10000, 1000)
        wood = COVER_CODES["wood with broadleaf"]

        def cover(code, grass_in_west):
            codes = np.full((2 * size, 2 * size), code, dtype=np.uint8)
            codes[:, :size] = wood if code == wood else 0
            stocking = np.zeros_like(codes)
            stocking[:, size:] = 255

            def sample(xy):
                cover = ((xy[:, 0] < 9000) == grass_in_west).astype(float)
                empty = np.zeros_like(cover)
                return OpenGroundSample(cover, empty, empty, cover, empty)

            with patch("outshine.terrain.horizon_cover.rasterize_samples", return_value=(codes, stocking)):
                return rasterize_cover(
                    [], bounds, size=size, source=source, vegetation_prior=prior, focal=780,
                    open_ground=SimpleNamespace(source=source, sample=sample),
                )

        def greenness(product):
            red, green = product.pixels[2, 2, :2].astype(int)
            return green - red

        for code in (wood, COVER_CODES["water"]):
            with self.subTest(code=code):
                meadow, covered = (cover(code, west) for west in (True, False))
                self.assertGreater(greenness(meadow), greenness(covered))
                self.assertGreater(greenness(meadow.regional), greenness(covered.regional))
                if code == wood:
                    np.testing.assert_array_equal(
                        meadow.woodland_profile[2, 2, (0, 1, 3)], covered.woodland_profile[2, 2, (0, 1, 3)],
                    )

    def test_bank_distance_matches_filled_water_across_islands_and_remote_batches(self):
        lake = shapely.box(-500, -500, 500, 500) - shapely.box(-100, -100, 100, 100)
        inland = lake | shapely.box(800, -50, 850, 50)
        water = inland | shapely.box(1200, -500, 1800, 500)
        habitat = OpenGroundHabitat(None, None, water, 7, 4, inland_water=inland)
        for xy in (
            np.array([[0., 0.], [10., 0.]]),
            np.array([[250., 0.], [260., 0.]]),
            np.array([[1300., 0.], [1400., 0.]]),
            np.array([[100., 0.], [90., 0.], [501., 502.], [820., 0.], [865., 0.]]),
            np.empty((0, 2)),
        ):
            expected = np.minimum(shapely.distance(inland, shapely.points(xy)), BANK_INFLUENCE_M)
            np.testing.assert_array_equal(habitat._bank_distance(xy), expected)

    def test_bank_reach_preserves_wet_interiors_islands_and_range_boundaries(self):
        lake = shapely.box(-340, -340, 340, 340) - shapely.box(-102, -102, 102, 102)
        water = lake | shapely.box(680, -1200, 681, 1200)
        habitat = OpenGroundHabitat(None, None, water, 7, 4)
        xy = np.indices((81, 81)).reshape(2, -1).T * 17. - 680.
        xy[1:5] = [[374., 0.], [np.nextafter(374., 0.), 0.], [646., 0.], [0., 0.]]
        edges = np.arange(len(habitat._banks))
        near = _bank_reach(habitat._banks, edges, xy, xy.min(axis=0), np.ptp(xy, axis=0))
        self.assertIsNotNone(near)
        self.assertTrue(near[1:4].all())
        self.assertFalse(near[4])
        wet = shapely.intersects_xy(water, *xy.T)
        self.assertTrue(np.any(wet & ~near))
        expected = np.minimum(shapely.distance(water, shapely.points(xy)), BANK_INFLUENCE_M)
        np.testing.assert_array_equal(habitat._bank_distance(xy, wet=wet), expected)
        np.testing.assert_array_equal(habitat._bank_distance(xy), expected)

    def test_dense_bank_search_preserves_bent_lines(self):
        line = shapely.LineString([(-30, -20), (0, 20), (20, -20)])
        xy = np.random.default_rng(31).uniform(-30, 30, size=(4096, 2))
        expected = np.minimum(shapely.distance(line, shapely.points(xy)), BANK_INFLUENCE_M)
        np.testing.assert_array_equal(_dense_bank_distances(shapely.STRtree([line]), xy), expected)
        habitat = OpenGroundHabitat(None, None, shapely.Polygon(), 7, 4, inland_water=line)
        with patch("outshine.vegetation.open_ground.grid_distances", side_effect=AssertionError):
            np.testing.assert_array_equal(habitat._bank_distance(xy), expected)

    def test_dense_bank_search_keeps_competing_edges_islands_and_range_limit(self):
        lake = shapely.box(-120, -120, 120, 120) - shapely.box(-46, -46, 46, 46)
        inland = lake | shapely.box(128, 10, 135, 16)
        habitat = OpenGroundHabitat(None, None, inland, 7, 4)
        rng = np.random.default_rng(7)
        xy = rng.uniform([-50, -50], [175, 50], size=(24000, 2))
        xy[:6] = [[124, 12], [125, 12], [169, 12], [170, 12], [46, 0], [0, 0]]
        dry = xy[~shapely.intersects_xy(inland, *xy.T)]
        expected = np.minimum(shapely.distance(inland, shapely.points(dry)), BANK_INFLUENCE_M)
        np.testing.assert_array_equal(_dense_bank_distances(habitat._banks, dry), expected)
        expected = np.minimum(shapely.distance(inland, shapely.points(xy)), BANK_INFLUENCE_M)
        np.testing.assert_array_equal(habitat._bank_distance(xy), expected)

    def test_dense_bank_search_defers_crowded_edges_and_sparse_points(self):
        edges = shapely.linestrings([[[0, 0], [0, 40]]] * 32)
        index = shapely.STRtree(edges)
        xy = np.tile([[1., 1.], [1., 20.]], (2048, 1))
        self.assertIsNone(_dense_bank_distances(index, xy))
        xy[-1] = 10000
        self.assertIsNone(_dense_bank_distances(index, xy))

    def test_procedural_open_cover_reaches_the_horizon_without_mapped_parcels(self):
        source = SimpleNamespace(lat=46, lon=20, datum=100, metres=np.array([77200, 111000]))
        source.metric = lambda lon, lat: local_metric(lon, lat, (20, 46), source.metres)
        lake = shapely.box(3500, 3000, 4300, 4200)
        wood = shapely.box(5000, 3500, 6400, 6400)
        common = [(COVER_CODES["water"], lake), (COVER_CODES["wood"], wood)]
        mapped = [
            (COVER_CODES["dry crop"], shapely.box(1800, 500, 4000, 6400)),
            (COVER_CODES["scrub"], shapely.box(4000, 1720, 5800, 4900)),
        ]
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        habitat = OpenGroundHabitat(source, lambda xy: np.zeros(len(xy)), lake, 7, 4.7)
        procedural, parcels = [
            rasterize_cover(
                footprints, (0, 0, 6400, 6400), size=64, source=source,
                vegetation_prior=prior, focal=760, open_ground=habitat,
            )
            for footprints in (common, common + mapped)
        ]
        np.testing.assert_array_equal(procedural.pixels, parcels.pixels)
        np.testing.assert_array_equal(procedural.regional.pixels, parcels.regional.pixels)
        self.assertEqual(procedural.regional.pixels[10, 10, 3], 0)
        self.assertGreater(procedural.regional.pixels[22, 35, 3], 60)
        self.assertEqual(procedural.regional.pixels[35, 39, 3], 0)
        self.assertFalse(np.array_equal(procedural.pixels[22, 35], procedural.pixels[35, 39]))
        self.assertFalse(np.array_equal(procedural.pixels[44, 55], procedural.pixels[44, 45]))

    def test_generated_woodland_material_preserves_low_cover_in_lit_gaps(self):
        source = SimpleNamespace(lat=46., lon=20., datum=100., metres=np.array([77200., 111132.]))
        source.metric = lambda lon, lat: local_metric(lon, lat, (source.lon, source.lat), source.metres)
        wet = SimpleNamespace(root_zone=lambda *_, **__: SimpleNamespace(
            water=SimpleNamespace(annual_supply=1.0, seasonal_supply=0.9, growing_use_mm=640),
            warmest_temperature=25., seasonal_temperature=22., growing_temperature=18.,
        ))
        woodland = SimpleNamespace(sample=lambda lat, lon: SimpleNamespace(
            score=np.full_like(lat, 0.7), conifer_share=np.zeros_like(lat),
        ))
        lake = shapely.box(7100, -240, 7700, 240)
        stand = WoodlandSupport(shapely.box(-7000, -7000, 7000, 7000), 7000)
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)

        def render(openness, estimated=0.5, minerals=None):
            habitat = OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), lake, 41, 6., wet,
                canopy_light=lambda xy: np.where(xy[:, 0] < 6700, openness, estimated),
                substrate=minerals,
            )
            return rasterize_cover(
                [(COVER_CODES["water"], lake)], (5000, -600, 9000, 600),
                size=100, source=source, vegetation_prior=prior, focal=300,
                open_ground=habitat, woodland_habitat=woodland, woodland_support=stand,
            )

        shadow, lit, distant_shade = render(0.08), render(0.92), render(0.08, 0.08)
        rock = render(0.08, minerals=SimpleNamespace(sample=lambda lat, lon: np.tile((0.8, 0.2), (len(lat), 1))))
        for shaded, brighter, distant in (
            (shadow, lit, distant_shade), (shadow.regional, lit.regional, distant_shade.regional),
        ):
            a, b = shaded.woodland_profile, brighter.woodland_profile
            np.testing.assert_array_equal(a[..., :2], b[..., :2])
            self.assertGreater(b[28:33, 20:25, 2].mean(), a[28:33, 20:25, 2].mean() + 2)
            np.testing.assert_array_equal(shaded.pixels[30:70, 85:90], brighter.pixels[30:70, 85:90])
            np.testing.assert_array_equal(a[..., :2], distant.woodland_profile[..., :2])
            far_floor = distant.woodland_profile[30:70, 85:90, 2]
            self.assertLess(far_floor.mean(), a[30:70, 85:90, 2].mean() - 2)
            np.testing.assert_array_equal(b[47:53, 57:62], 0)

        for soil_floor, exposed_rock in ((shadow, rock), (shadow.regional, rock.regional)):
            a, b = soil_floor.woodland_profile, exposed_rock.woodland_profile
            np.testing.assert_array_equal(a[..., :2], b[..., :2])
            self.assertGreater(b[28:33, 20:25, 2].mean(), a[28:33, 20:25, 2].mean() + 1)
            np.testing.assert_array_equal(soil_floor.pixels[47:53, 57:62], exposed_rock.pixels[47:53, 57:62])

    def test_open_ground_material_passes_share_optical_depth(self):
        source = SimpleNamespace(lat=46, lon=20, datum=100, metres=np.array([77200, 111000]))
        habitat = OpenGroundHabitat(
            source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, 4.7,
        )
        sample = habitat.sample(np.column_stack((np.arange(100), np.zeros(100))))
        share = np.linspace(0, 1, 100)
        regional = open_ground_optics(sample, share=share)
        local = open_ground_optics(sample, share=1 - share)
        np.testing.assert_allclose(
            local + (1 - local[:, 3, None]) * regional, open_ground_optics(sample),
        )
        uniform = sample._replace(
            abundance=np.full(100, 0.85), straw=np.zeros(100), herbs=np.zeros(100),
            turf=np.full(100, 0.8),
        )
        rendered_turf = open_ground_optics(uniform, unresolved=0)
        filtered_sward = open_ground_optics(uniform)
        stems_only = open_ground_optics(uniform._replace(turf=np.zeros(100)))
        gaps = 1 - stems_only[:, 3]
        np.testing.assert_allclose(
            filtered_sward[:, 3], stems_only[:, 3] + gaps * rendered_turf[:, 3],
        )
        under_stems = filtered_sward[:, 1] - stems_only[:, 1]
        self.assertTrue(np.all(under_stems > 0))
        self.assertTrue(np.all(under_stems < gaps * rendered_turf[:, 1]))
        self.assertTrue(np.all(filtered_sward[:, 3] > rendered_turf[:, 3]))
        self.assertTrue(np.all(
            filtered_sward[:, 1] / filtered_sward[:, 3]
            < rendered_turf[:, 1] / rendered_turf[:, 3]
        ))

        closed = uniform._replace(turf=np.full(100, 0.95))
        sparse = uniform._replace(turf=np.full(100, 0.26))
        self.assertGreater(open_ground_optics(closed, unresolved=0)[0, 3], 0.95)
        self.assertLess(open_ground_optics(sparse, unresolved=0)[0, 3], 0.5)

    def test_open_ground_horizon_uses_resolved_soil_through_empty_cover(self):
        source = SimpleNamespace(
            lat=44, lon=20, datum=100, metres=np.array([77200, 111000]),
            metric=lambda lon, lat: np.column_stack((lon - 20, lat - 44)) * [77200, 111000],
        )
        habitat = OpenGroundHabitat(
            source, lambda xy: np.full(len(xy), np.nan), shapely.Polygon(), 7, 4.7,
        )
        material = "patagonian gravel soil"
        cover = rasterize_cover(
            [], (-600, -600, 600, 600), size=8, source=source,
            open_ground=habitat, ground_material=material,
        )
        colour, roughness = SURFACES[material]
        expected = np.rint(np.array((*colour, roughness)) * 255)
        np.testing.assert_array_equal(cover.pixels, np.broadcast_to(expected, (8, 8, 4)))

    def test_background_evidence_fills_gaps_and_refines_generic_woodland(self):
        source = SimpleNamespace(lat=0, lon=0)

        def local_cover(lat, lon):
            return np.where(lon > 0, 30, 0), np.zeros(len(lat))

        atlas = SimpleNamespace(
            background_cover=True, land_cells=local_cover,
            background_cells=lambda lat, lon: (np.full(len(lat), 10), np.ones(len(lat), dtype="u1")),
        )
        names = COVER_CODES
        wood = shapely.box(-40, -40, 40, 40)
        lake = shapely.box(-11, -11, 11, 11)
        opening = shapely.box(18, 18, 40, 40)
        known_pines = shapely.box(-40, 18, -18, 40)
        lower, upper = np.array([-80, -80]), np.array([80, 80])
        for fine in (False, True):
            result, _ = rasterize_samples(
                [(names["wood"], wood), (names["water"], lake)],
                lower, upper, (8, 8), source=source, atlas=atlas, subpixels=fine,
                woodland_stands=(("Scots pine", known_pines),), woodland_openings=opening,
            )
            self.assertEqual(result[0, 0], names["wood with evergreen conifer"])
            self.assertEqual(result[0, -1], names["grass"])
            self.assertEqual(result[5, 5], names["wood with evergreen conifer"])
            self.assertEqual(result[8, 8], names["water"])
            self.assertEqual(result[10, 10], names["woodland opening"])
            self.assertEqual(result[10, 5], names["wood with Scots pine"])

    def test_occluded_horizon_keeps_independent_regional_optics(self):
        source = SimpleNamespace(lat=0., lon=0., metres=np.array([111319.49, 111132.]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)

        def sample(lat, lon):
            return SimpleNamespace(score=np.full_like(lat, 0.8), conifer_share=np.zeros_like(lat))

        args = {
            "footprints": [], "bounds": (6000, -600, 9000, 600), "size": 64, "source": source,
            "vegetation_prior": prior, "focal": 300, "woodland_habitat": SimpleNamespace(sample=sample),
        }
        full = rasterize_cover(**args, regional_texel_m=20)
        with patch.object(horizon_cover, "_horizon_pixels", side_effect=AssertionError), patch.object(
            horizon_cover, "rasterize_samples", wraps=rasterize_samples,
        ) as samples:
            clipped = rasterize_cover(**args, regional_texel_m=20, include_horizon=False)
            self.assertEqual(samples.call_count, 1)
            self.assertTrue(samples.call_args.kwargs["subpixels"])
        self.assertTrue(full.pixels.any())
        self.assertIsNone(clipped.pixels)
        self.assertEqual(full.pixels.shape[:2], (clipped.reserved_size,) * 2)
        self.assertEqual(full.crown_side_ratio, clipped.crown_side_ratio)
        for name in ("pixels", "roughness", "woodland_profile", "transform"):
            np.testing.assert_array_equal(getattr(full.regional, name), getattr(clipped.regional, name))

        # Without an independent regional grid the same samples supply both layers.
        shared = rasterize_cover(**args, include_horizon=False)
        np.testing.assert_array_equal(shared.pixels, full.pixels)
        np.testing.assert_array_equal(shared.woodland_profile, full.woodland_profile)

    def test_regional_grid_retains_narrow_clearings_in_the_crown_transition(self):
        source = SimpleNamespace(lat=48.6, lon=8.2, metres=np.array([73000, 111000]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        clearing = shapely.box(-1202, -4900, -1178, -4500)
        wood = shapely.box(-1600, -5500, -800, -3800).difference(clearing)
        options = {
            "size": 256, "source": source, "vegetation_prior": prior, "focal": 780,
            "woodland_stands": ((abies.SPECIES, wood),),
        }
        coarse, detail = [
            rasterize_cover(
                [(COVER_CODES["wood"], wood)], (-20000, -12000, 20000, 0),
                regional_texel_m=texel, **options,
            )
            for texel in (None, 12)
        ]

        def opacity(cover, x, y):
            east, north, sx, sy = cover.transform
            h, w = cover.pixels.shape[:2]
            return cover.pixels[int((y - north) * sy * h), int((x - east) * sx * w), 3]

        np.testing.assert_array_equal(coarse.pixels, detail.pixels)
        self.assertGreater(opacity(coarse.regional, -1190, -4700), 0)
        self.assertEqual(opacity(detail.regional, -1190, -4700), 0)
        self.assertGreater(opacity(detail.regional, -1230, -4700), 100)
        h, w = detail.regional.pixels.shape[:2]
        dx, dy = 1 / (np.array([w, h]) * detail.regional.transform[2:])
        self.assertAlmostEqual(dx, dy)
        self.assertLess(dx, 13.0)

    def test_regional_atlas_samples_preserve_evidence_on_each_side_of_an_edge(self):
        source = SimpleNamespace(lat=0, lon=0)

        def land_cells(lat, lon):
            return np.where(lon < 0, 10, 30), np.zeros(len(lat))

        evidence = SimpleNamespace(land_cells=land_cells)
        codes = np.zeros((2, 2), dtype=np.uint8)
        codes[1, 0] = COVER_CODES["water"]
        fill_atlas_cover(codes, source, evidence, np.array([-6, -6]), np.array([6, 6]), subpixels=True)
        np.testing.assert_array_equal(
            codes,
            [[COVER_CODES["wood"], COVER_CODES["grass"]],
             [COVER_CODES["water"], COVER_CODES["grass"]]],
        )

    def test_empty_crown_spans_preserve_both_quarter_fields(self):
        for shape in ((3, 7), (8, 12)):
            h, w = shape
            depth = np.zeros((h, 2, w, 2))
            weights = np.zeros_like(depth, dtype=np.float32)
            for filled in (False, True):
                if filled:
                    depth[0, 0, 0, 0] = np.nextafter(1., 2.)
                    weights[-1, 1, -1, 1] = 0.25
                record = cover_cache._pack_roots(depth, weights)
                self.assertLess(record["depth"].size, depth.size)
                actual = tuple(cover_cache._unpack_roots(record, shape))
                np.testing.assert_array_equal(actual[0], depth, strict=True)
                np.testing.assert_array_equal(actual[1], weights, strict=True)
                record["active"] = record["active"][:-1]
                with self.assertRaises(ValueError):
                    tuple(cover_cache._unpack_roots(record, shape))

    def test_crown_refresh_preserves_neighbour_order_at_grid_edges_and_holes(self):
        rng = np.random.default_rng(419)
        origin = np.array([12.31, -504.21])
        pitch = np.full(2, 12.)
        shape = (38, 51)
        roots = origin + rng.uniform([-30, -30], [650, 490], size=(5000, 2))
        roots[:3] = origin + [[-3, 8], [240, 240], [614, 449]]
        coverage = shapely.box(-50, -600, 700, 10) - shapely.box(225, -310, 265, -260)
        field = CrownPlan(roots, rng.uniform(10., 80., len(roots))).cover(coverage)
        fractions = rng.random(len(roots), dtype=np.float32)
        grid = horizon_cover._root_grid(field, origin, pitch, shape, fractions)
        for index in (0, 1, 2, 1):
            fractions[index] = 0 if fractions[index] else 1
            x, y = np.floor((roots[index] - origin) / pitch).astype(int)
            rows, cols = np.indices(shape)
            dirty = (abs(rows - y) <= 3) & (abs(cols - x) <= 3)
            with patch.object(field.support, "grid_weights", side_effect=AssertionError):
                grid = horizon_cover._root_grid(field, origin, pitch, shape, fractions, (*grid, dirty))
            full = horizon_cover._root_grid(field, origin, pitch, shape, fractions)
            for actual, expected in zip(grid, full, strict=True):
                np.testing.assert_array_equal(actual, expected, strict=True)

    def test_sparse_crown_refresh_crops_receivers_and_keeps_outside_roots(self):
        origin = np.array([-414.7, 91.25])
        pitch = np.full(2, 12.)
        shape = (72, 128)
        # Two separated receivers, roots just beyond both window edges,
        # and one stand in the gap which cannot affect either receiver.
        cells = np.array([[7, 8], [9, 9], [60, 32], [93, 55], [95, 57]])
        roots = origin + cells * pitch
        field = CrownPlan(roots, np.full(len(roots), 60.)).cover(shapely.box(-500, 0, 1200, 1000))
        fractions = np.ones(len(roots))
        full, weights = horizon_cover._root_grid(field, origin, pitch, shape, fractions)
        dirty = np.zeros(shape, dtype=bool)
        dirty[8, 8] = dirty[55, 93] = True
        depth = np.full_like(full, -1.)
        scatter = CrownPlan.grid_moments
        with patch.object(CrownPlan, "grid_moments", autospec=True, side_effect=scatter) as call:
            horizon_cover._root_grid(field, origin, pitch, shape, fractions, (depth, weights, dirty))
        plan, _, first, size, *_ = call.call_args.args
        np.testing.assert_array_equal(first, [16, 16])
        np.testing.assert_array_equal(size, [172, 96])
        np.testing.assert_array_equal(plan.xy, roots[[0, 1, 3, 4]])
        np.testing.assert_array_equal(depth, np.where(dirty[:, None, :, None], full, -1.))

    def test_regional_woodland_refreshes_changed_crowns_paths_and_ranges(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache = Path(directory.name)
        rng = np.random.default_rng(80)
        shape = (21, 29)
        paths = TerrainField(np.ones((6, 8, 1), dtype=np.float32), shape)
        ground = TerrainField(rng.random((8, 9, 4), dtype=np.float32), shape)
        wood = COVER_CODES["wood"]
        other = COVER_CODES["wood with broadleaf"]
        codes = np.tile(np.array([[wood, other], [wood, 0]], dtype=np.uint8), shape)
        stocking = rng.integers(50, 255, size=codes.shape, dtype=np.uint8)
        palette = np.full((256, 4), 90, dtype=np.uint8)
        woodland = {
            code: WoodlandOptics(.7, rng.random(4), rng.random(4), ratio)
            for code, ratio in ((wood, .6), (other, 1.))
        }
        origin = np.array([2000., 100.])
        pitch = np.full(2, 12.)
        roots = origin + [[124., 111.], [229., 185.]]
        cover = CrownPlan(roots, np.array([600., 850.])).cover(shapely.box(2050, 150, 2300, 320))
        fractions = np.array([1., 0.], dtype=np.float32)
        ranges = np.full(shape, 6000.)

        def draw(directory):
            source = SimpleNamespace(
                lat=0., lon=0., cover_cache=directory,
                metric=lambda lon, lat: np.column_stack((lon, lat)),
            )
            view = SimpleNamespace(distance=lambda xy: ranges.ravel())
            with (
                patch.object(horizon_cover, "woodland_view_field", return_value=paths),
                patch.object(horizon_cover, "open_ground_field", return_value=ground),
            ):
                result = regional_vegetation(
                    codes, palette, np.ones(shape), origin, pitch, 880,
                    woodland=woodland, source=source, crown_view=view, stocking=stocking,
                    open_ground=object(), rooted_cover=cover, omitted_fraction=fractions,
                    stocked_depth=.75,
                )
            return result.pixels, result.roughness, result.woodland_profile

        def compare():
            actual = draw(cache)
            for first, second in zip(actual, draw(None), strict=True):
                np.testing.assert_array_equal(first, second, strict=True)
            return actual

        initial = compare()
        with patch.object(horizon_cover, "sampled_woodland", side_effect=AssertionError):
            replay = draw(cache)
        for first, second in zip(initial, replay, strict=True):
            np.testing.assert_array_equal(first, second)
        fractions[:] = [0., .75]
        with patch.object(horizon_cover, "sampled_woodland", wraps=sampled_woodland) as sample:
            moved = draw(cache)
            self.assertLess(len(sample.call_args.args[0]), np.prod(shape))
        self.assertFalse(np.array_equal(moved[0], initial[0]))
        compare()
        paths.nodes[2, 3] = 3.
        with patch.object(CrownPlan, "grid_moments", side_effect=AssertionError):
            tilted = draw(cache)
        compare()
        self.assertFalse(np.array_equal(tilted[0], moved[0]))
        ranges[2:4, 3:7] = 300.
        self.assertFalse(np.array_equal(compare()[0], tilted[0]))
        (record,) = cache.glob("*.npz")
        record.write_bytes(b"broken")
        compare()
        stocking[:] = 0
        compare()
        ground.nodes[:] *= .4
        compare()

    def test_bounded_regional_cover_preserves_the_grid_and_filtered_interior(self):
        shape = (17, 1101)
        source = SimpleNamespace(lat=0., lon=0., metric=lambda lon, lat: np.column_stack((lon, lat)))
        calls = []

        def sample(xy):
            calls.append(len(xy))
            cover = .5 + .4 * np.sin(xy[:, 0] * 2000)
            zero = np.zeros_like(cover)
            return OpenGroundSample(cover, zero, zero, cover, zero)

        habitat = SimpleNamespace(source=source, sample=sample, field_key="test")
        wood = COVER_CODES["wood"]
        codes = np.tile(np.array([[wood, 0], [0, 0]], dtype=np.uint8), shape)
        optics = np.array([.12, .15, .09, .4])

        def draw(radius):
            return regional_vegetation(
                codes, np.full((256, 4), 80, dtype=np.uint8), np.ones(shape),
                np.array([-6600., -96.]), np.full(2, 12.), 880,
                woodland={wood: WoodlandOptics(.6, optics, optics, 1.)},
                open_ground=habitat, radius=radius,
            )

        with TemporaryDirectory() as directory:
            source.cover_cache = Path(directory)
            bounded = draw(1024.)
            count = sum(calls)
            self.assertGreater(count, 0)
            calls.clear()
            draw(1024.)
            self.assertFalse(calls)
            full = draw(None)
            self.assertGreater(sum(calls), count)
        self.assertEqual(full.transform, bounded.transform)
        for channel in ("pixels", "roughness", "woodland_profile"):
            expected = getattr(full, channel)
            actual = getattr(bounded, channel)
            self.assertEqual(expected.shape, actual.shape)
            np.testing.assert_array_equal(expected[:, 300:800], actual[:, 300:800])
            self.assertTrue(expected[:, 10].any())
            self.assertFalse(actual[:, 10].any())

    def test_regional_cover_transfers_each_class_before_combining_optics(self):
        codes = np.zeros((16, 16), dtype=np.uint8)
        wood, scrub = COVER_CODES["wood"], COVER_CODES["scrub"]
        codes[6:8, 6:8] = (wood, scrub)
        palette = np.zeros((256, 4), dtype=np.uint8)
        palette[wood] = (120, 0, 0, 160)
        palette[scrub] = (0, 200, 0, 240)
        optics = np.array([120 / 255, 0, 0, (160 / 255)**4])
        cover = regional_vegetation(
            codes, palette, np.ones((8, 8)), np.array([2000, -80]), np.array([40, 40]), 880,
            woodland={wood: WoodlandOptics(0.6, optics, optics, 1.0)},
        )
        share = unresolved_woodland_share(np.hypot(2140, 60), 880)
        self.assertGreater(share, 0)
        self.assertLess(share, 1)
        crown = unresolved_canopy_cover(0.6, share)
        amount = crown + (1 - crown) * share
        np.testing.assert_array_equal(
            cover.pixels[3, 3], np.rint((60 * amount, 100, 0, 127.5 * (1 + amount))),
        )
        self.assertEqual(cover.roughness[3, 3], round(80 * amount + 120))
        np.testing.assert_array_equal(cover.woodland_profile[3, 3], np.rint((
            127.5 * crown, 240 * .2126 * crown, 240 * .2126 * (1 - crown) * share, 127.5,
        )))
        np.testing.assert_array_equal(cover.woodland_profile[4, 4], 0)

    def test_woodland_transfer_follows_camera_range_with_a_fixed_source_fade(self):
        wood = COVER_CODES["wood"]
        codes = np.zeros((16, 16), dtype=np.uint8)
        codes[6:8, 6:8] = wood
        palette = np.zeros((256, 4), dtype=np.uint8)
        optics = np.array([0.08, 0.13, 0.04, 0.85**4])
        position = np.array([[2140., 60.]])
        source_range = np.linalg.norm(position, axis=1)

        def response(eye):
            camera = CrownView(np.array(eye), lambda xy: np.full(len(xy), 13.))
            view_range = camera.distance(position)
            canopy = unresolved_canopy_cover(
                0.6, unresolved_woodland_share(view_range, 880, coverage_distance=source_range),
            )
            cover = regional_vegetation(
                codes, palette, np.ones((8, 8)), np.array([2000, -80]), np.array([40, 40]), 880,
                woodland={wood: WoodlandOptics(0.6, optics, optics, 1.)}, crown_view=camera,
            )
            projected = 0 if cover is None else cover.woodland_profile[3, 3, 0]
            self.assertEqual(projected, np.rint(canopy[0] * 255))
            return canopy[0]

        original = response((0., 0., 320.))
        self.assertLess(response((420., 0., 320.)), original)
        self.assertGreater(response((0., 0., 1420.)), original)
        self.assertEqual(woodland_visibility(5.5, 900, 880, coverage_distance=7200), 0.)

    def test_woodland_transfer_reduces_floor_light_in_closed_stands(self):
        overhead = canopy_transfer_texture(1.0, 128)
        low_sun = canopy_transfer_texture(0.35, 128)
        np.testing.assert_allclose(overhead[-1, 0, :2], 1, atol=0.02)
        self.assertLess(low_sun[-1, 90, 1], overhead[-1, 90, 1])
        self.assertLess(overhead[-1, 90, 1], overhead[-1, 90, 0])
        self.assertLess(overhead[-1, 90, 1], overhead[-1, 10, 1])

    def test_woodland_transfer_uses_the_measured_side_area_of_the_crown(self):
        top, side = ordinary_crown_projection()
        ratio = side / top
        self.assertGreater(ratio, 1)
        self.assertEqual(canopy_ray_path(1., ratio, 0.12), 1)
        self.assertAlmostEqual(canopy_ray_path(0., ratio, 0.12), ratio / 0.12)
        self.assertGreater(canopy_ray_path(0.5, ratio, 0.12), canopy_ray_path(0.5, 1., 0.12))
        cosine = 0.35
        size = 32
        shaped = canopy_transfer_texture(cosine, size, side_ratio=ratio)
        reference = canopy_transfer_texture(cosine, size)
        np.testing.assert_array_less(shaped[..., 1], reference[..., 1])
        depth = -np.log1p(-(12.5 / size))
        expected = np.exp(-depth * canopy_ray_path(cosine, ratio, 0.04))
        self.assertAlmostEqual(shaped[8, 12, 1], expected)
        np.testing.assert_array_less(shaped[..., 2], reference[..., 2])
        np.testing.assert_array_equal(shaped[8, :, 2], shaped[21, :, 2])
        self.assertGreater(shaped[8, 0, 2], shaped[8, 12, 2])
        self.assertLess(shaped[8, 12, 2], np.exp(-depth))

    def test_upright_crowns_project_over_tilted_ground_by_the_area_of_the_slope(self):
        top, side = ordinary_crown_projection()
        ratio = side / top
        point = np.zeros((1, 2))
        eye = np.array([100., 0., 100.])
        for slope in (-0.5, 0., 0.5):
            view = CrownView(eye, lambda xy, slope=slope: slope * xy[:, 0])
            expected = np.hypot(1, ratio) / (1 - slope)
            np.testing.assert_allclose(view.ground_path(point, 20, ratio), expected)
        overhead = CrownView(np.array([0., 0., 100.]), lambda xy: xy[:, 0])
        np.testing.assert_allclose(overhead.ground_path(point, 20, ratio), 1.)

    def test_both_material_maps_use_directional_cover_without_reprojecting_light_depth(self):
        source = SimpleNamespace(lat=0., lon=0., metres=metres_at(0.))
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), source.metres)
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        habitat = SimpleNamespace(sample=lambda lat, lon: SimpleNamespace(
            score=np.full(lat.shape, 0.9), conifer_share=np.zeros(lat.shape),
        ))
        bounds = (8500., -700., 9900., 700.)
        water = (COVER_CODES["water"], shapely.box(8900, -180, 9200, 180))
        view = CrownView(np.array([0., 0., 2200.]), lambda xy: np.zeros(len(xy)))
        vertical, oblique = [
            rasterize_cover(
                [water], bounds, size=70, source=source, vegetation_prior=prior, focal=650,
                woodland_habitat=habitat, crown_view=camera,
            )
            for camera in (None, view)
        ]
        for before, after in ((vertical, oblique), (vertical.regional, oblique.regional)):
            a, b = before.woodland_profile, after.woodland_profile
            np.testing.assert_array_equal(a[..., (0, 3)], b[..., (0, 3)])
            self.assertGreater(b[35, 55, 1], a[35, 55, 1])
            self.assertLess(b[35, 55, 2], a[35, 55, 2])
            np.testing.assert_array_equal(a[35, 25], 0)
            np.testing.assert_array_equal(a[35, 25], b[35, 25])

    def test_crown_normal_filter_broadens_gloss_in_both_maps_without_changing_cover(self):
        source = SimpleNamespace(lat=0., lon=0., metres=metres_at(0.))
        source.metric = lambda lon, lat: local_metric(lon, lat, (0., 0.), source.metres)
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        habitat = SimpleNamespace(sample=lambda lat, lon: SimpleNamespace(
            score=np.full(lat.shape, 0.9), conifer_share=np.zeros(lat.shape),
        ))
        view = CrownView(np.array([0., 0., 2200.]), lambda xy: np.zeros(len(xy)))

        def materials():
            return rasterize_cover(
                [], (8500., -700., 9900., 700.), size=70, source=source,
                vegetation_prior=prior, focal=650, woodland_habitat=habitat, crown_view=view,
            )

        broadleaf, needles = ordinary_crown_normal_lengths()
        self.assertTrue(0 < broadleaf < needles < 1)
        alpha_squared = SURFACES["foliage"][1]**4
        self.assertEqual(toksvig_alpha_squared(alpha_squared, 1.0), alpha_squared)
        self.assertEqual(toksvig_alpha_squared(1.0, 0.0), 1.0)
        self.assertGreater(toksvig_alpha_squared(alpha_squared, broadleaf), alpha_squared)
        with patch("outshine.terrain.horizon_cover.ordinary_crown_normal_lengths", return_value=(1., 1.)):
            unfiltered = materials()
        filtered = materials()
        for before, after in ((unfiltered, filtered), (unfiltered.regional, filtered.regional)):
            np.testing.assert_array_equal(before.pixels[..., :3], after.pixels[..., :3])
            np.testing.assert_array_equal(before.woodland_profile, after.woodland_profile)
        self.assertGreater(filtered.pixels[35, 55, 3], unfiltered.pixels[35, 55, 3])
        self.assertGreater(filtered.regional.roughness[35, 55], unfiltered.regional.roughness[35, 55])
        np.testing.assert_array_equal(filtered.regional.pixels[..., 3], unfiltered.regional.pixels[..., 3])

    def test_crown_light_moves_the_direct_shadow_independently_of_the_sky(self):
        height = np.full((64, 64), 0.25, dtype=np.float32)
        height[:, 32] = 0.8
        north = canopy_lighting_tile(height, np.array([0., 1., 0.15]))
        south = canopy_lighting_tile(height, (0., -1., 0.15))
        self.assertEqual(north.dtype, np.float32)
        np.testing.assert_array_equal(north[..., 1], south[..., 1])
        self.assertLess(north[32, 33, 0], 0.3)
        self.assertGreater(north[32, 31, 0], 0.95)
        self.assertLess(south[32, 31, 0], 0.3)
        self.assertGreater(south[32, 33, 0], 0.95)
        self.assertLess(north[32, 33, 1], north[32, 16, 1])
        flat = canopy_lighting_tile(np.zeros_like(height), (1., 0., 0.7))
        np.testing.assert_array_equal(flat[..., :2], 1.)

    def test_rooted_light_follows_crown_positions_and_reverses_with_the_sun(self):
        crown = np.array([[3., 3.]])
        area, height = np.array([86.]), np.array([14.])
        bounds = shapely.box(-540, -540, 540, 540)
        envelope = CrownPlan(crown, area).envelope(height, bounds)
        east = rooted_lighting(envelope, (1., 0., 0.15), 1.4)[0]
        west = rooted_lighting(envelope, (-1., 0., 0.15), 1.4)[0]
        peak_y, peak_x = np.unravel_index(np.argmax(east[..., 2]), envelope.shape)
        positions = np.array((peak_x, peak_y)) + 0.5
        np.testing.assert_array_equal(np.array(envelope.transform[:2]) + positions * CROWN_ENVELOPE_TEXEL_M, crown[0])
        np.testing.assert_array_equal(east[..., 1:], west[..., 1:])
        left, right = (peak_y, peak_x - 2), (peak_y, peak_x + 2)
        self.assertLess(east[left][0], east[right][0])
        self.assertGreater(west[left][0], west[right][0])
        np.testing.assert_array_equal(east[0], 0.)
        self.assertEqual(east[peak_y, peak_x, 3], 1.)

    def test_rooted_envelope_keeps_metric_grid_alignment_across_coherent_crops(self):
        crown = np.array([[3., 3.]])
        area, height = np.array([86.]), np.array([14.])
        plan = CrownPlan(crown, area)
        first = plan.envelope(height, shapely.box(-540, -540, 540, 540))
        second = plan.envelope(height, shapely.box(-480, -540, 540, 540))
        cells = int(60. / CROWN_ENVELOPE_TEXEL_M)
        first_grid = first.height_grid(
            slice(0, first.shape[0]), slice(cells, first.shape[1]), 1
        )
        second_grid = second.height_grid(
            slice(0, second.shape[0]), slice(0, second.shape[1]), 1
        )
        np.testing.assert_array_equal(first_grid, second_grid)

    def test_crown_grid_weights_preserve_holes_and_partial_edges(self):
        bounds = shapely.box(-1800, -1800, 1800, 1800) - shapely.box(-300, -300, 300, 300)
        plan = CrownPlan(np.array([[900., 900.]]), np.array([80.]))
        envelope = plan.envelope(np.array([16.]), bounds)
        for start in (0, 125, 220, 290):
            tile = slice(start, start + 25)
            expected = envelope.weights(envelope.points(tile, tile, 2))
            if start in (125, 290):
                with patch.object(envelope.support, "weights", side_effect=AssertionError):
                    np.testing.assert_array_equal(envelope.grid_weights(tile, tile, 2), expected)
            else:
                np.testing.assert_array_equal(envelope.grid_weights(tile, tile, 2), expected)

    def test_rooted_light_reuses_the_crowns_but_updates_ground_shadows(self):
        roots = np.array([[3., 3.], [9., 15.]])
        plan = CrownPlan(roots, np.array([62., 85.]))
        height = np.array([14., 18.])
        bounds = shapely.box(-120., -120., 120., 120.)
        first = plan.envelope(height, bounds, floor=CrownFloor(plan.area, np.zeros_like(roots)))
        moved = plan.envelope(height, bounds, floor=CrownFloor(np.array([0., 85.]), roots / 100))
        beam = (0.72, 0.42, 0.16)
        sun = (-0.72, 0.42, 0.16)
        expected = rooted_lighting(moved, sun, 1.6)
        with TemporaryDirectory() as directory:
            source = SimpleNamespace(lat=0., lon=0., cover_cache=Path(directory))
            initial = rooted_lighting(first, beam, 1.4, source=source)
            with (
                patch.object(type(moved), "height_grid", side_effect=AssertionError),
                patch.object(moved.support, "weights", side_effect=AssertionError),
            ):
                actual = rooted_lighting(moved, sun, 1.6, source=source)
            np.testing.assert_array_equal(actual, expected)
            np.testing.assert_array_equal(initial[0][..., 1:], actual[0][..., 1:])
            self.assertFalse(np.array_equal(initial[0][..., 0], actual[0][..., 0]))
            self.assertFalse(np.array_equal(initial[1], actual[1]))

    def test_rooted_light_tracks_beam_crown_inputs_and_support_holes(self):
        roots = np.array([[3., 3.], [9., 15.]])
        area = np.array([62., 85.])
        height = np.array([14., 18.])
        bounds = shapely.box(-120., -120., 120., 120.)
        beam = (0.9, 0., 0.1)
        with TemporaryDirectory() as directory:
            source = SimpleNamespace(lat=0., lon=0., cover_cache=Path(directory))

            def draw(xy=roots, areas=area, heights=height, coverage=bounds, sun=beam):
                envelope = CrownPlan(xy, areas).envelope(heights, coverage)
                actual, floor = rooted_lighting(envelope, sun, 1.4, source=source)
                self.assertIsNone(floor)
                np.testing.assert_array_equal(actual, rooted_lighting(envelope, sun, 1.4)[0])
                return actual

            initial = draw()
            for change in (
                {"xy": roots + 3.}, {"areas": area / 2}, {"heights": height + 4.},
                {"coverage": bounds - shapely.box(-6., -6., 6., 6.)}, {"sun": (-0.9, 0., 0.1)},
            ):
                with self.subTest(change=change):
                    self.assertFalse(np.array_equal(initial, draw(**change)))

    def test_receiver_window_preserves_shadows_from_outside(self):
        roots = np.array([[3., 3.], [165., 25.], [440., 90.]])
        plan = CrownPlan(roots, np.array([62., 85., 88.]))
        floor = CrownFloor(plan.area, np.zeros_like(roots))
        envelope = plan.envelope(
            np.array([14., 18., 17.]), shapely.box(-420, -360, 530, 470), floor=floor,
        )
        radius = 120.
        beam = (.9, 0., .3)
        with patch("outshine.materials.canopy_material.ROOTED_SHADOW_TILE", 16):
            full = rooted_lighting(envelope, beam, 1.4)
            limited = rooted_lighting(envelope, beam, 1.4, receiver_radius=radius)
        x, y = [
            origin + (np.arange(size) + .5) * CROWN_ENVELOPE_TEXEL_M
            for origin, size in zip(envelope.transform[:2], envelope.shape[::-1], strict=True)
        ]
        inside = np.ix_(abs(y) <= radius, abs(x) <= radius)
        for actual, expected in zip(limited, full, strict=True):
            np.testing.assert_array_equal(actual[inside], expected[inside])
            self.assertLess(np.count_nonzero(actual[..., 3]), np.count_nonzero(expected[..., 3]))
        self.assertGreater(limited[1][inside][:, x[abs(x) <= radius] > 90, 0].max(), 0.)

    def test_rooted_light_halo_keeps_tile_seams_continuous(self):
        roots = np.array([[3., 3.], [110., 125.], [230., 163.], [240., 180.]])
        plan = CrownPlan(roots, np.array([62., 85., 88., 97.]))
        floor = CrownFloor(plan.area, np.zeros_like(roots))
        envelope = plan.envelope(
            np.array([14., 18., 17., 20.]), shapely.box(-420, -420, 680, 680), floor=floor,
        )
        beam = (0.72, 0.42, 0.16)
        whole = rooted_lighting(envelope, beam, 1.4)
        with patch("outshine.materials.canopy_material.ROOTED_SHADOW_TILE", 47):
            tiled = rooted_lighting(envelope, beam, 1.4)
        np.testing.assert_array_equal(tiled, whole)

    def test_crown_rasterization_matches_the_point_kernel_across_tile_halos(self):
        rng = np.random.default_rng(4207)
        roots = rng.uniform((-30, -60), (110, 55), (800, 2))
        areas = rng.uniform(45, 110, len(roots))
        heights = rng.uniform(9, 20, len(roots))
        plan = CrownPlan(roots, areas)
        envelope = plan.envelope(heights, shapely.box(-24, -36, 90, 42))
        rows, cols = slice(-5, 17), slice(-7, 23)
        points = envelope.points(rows, cols, 2)
        depth, area_height = plan.moments(
            points.reshape(-1, 2), CROWN_ENVELOPE_RADIUS_M, heights
        )
        mean_height = np.divide(
            area_height, depth, out=np.zeros_like(depth), where=depth > 0
        )
        expected = (-np.expm1(-depth) * mean_height).reshape(points.shape[:-1])
        np.testing.assert_allclose(
            envelope.height_grid(rows, cols, 2), expected, atol=1e-6, rtol=1e-7
        )

    def test_projected_crown_tiles_match_independent_point_queries(self):
        rng = np.random.default_rng(942)
        roots = rng.uniform((-150, -140), (160, 145), (400, 2))
        areas = rng.uniform(15, 70, len(roots))
        plan = CrownPlan(roots, areas)
        origin = np.array([-13.5, 7.5])
        first = np.array([-16, -11])
        size = np.array([29, 22])
        pitch = 3.0
        radius = 8.5
        x, y = [np.arange(n) + offset + 0.5 for n, offset in zip(size, first, strict=True)]
        points = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2) * pitch + origin
        for angle, stretch in ((0, 1), (0.37, 2), (-1.2, 12)):
            axis = np.array([np.cos(angle), np.sin(angle)])
            metric = np.eye(2) + (1 / stretch - 1) * np.outer(axis, axis)
            reference = CrownPlan(roots @ metric, areas)
            expected, _ = reference.moments(points @ metric, radius)
            actual, _ = plan.grid_moments(origin, first, size, pitch, radius, metric=metric)
            np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=1e-12)

    def test_rooted_light_follows_small_changes_in_beam_azimuth(self):
        plan = CrownPlan(np.array([[3., 3.]]), np.array([86.]))
        envelope = plan.envelope(np.array([14.]), shapely.box(-420, -420, 420, 420))
        # The older nearest-cell ray switched samples at this azimuth.
        angles = np.arccos(.75) + np.deg2rad(np.array([-.001, .001]))
        before, after = (
            rooted_lighting(envelope, (np.cos(angle), np.sin(angle), .23), 1.4)[0]
            for angle in angles
        )
        supported = before[..., 3] == 1.
        self.assertLess(before[..., 0][supported].min(), .5)
        np.testing.assert_allclose(before[..., 0], after[..., 0], atol=.001, rtol=0)

    def test_rooted_light_limits_shadow_variation_across_subpixel_origins(self):
        rng = np.random.default_rng(5309)
        roots = rng.uniform(-80., 80., (260, 2))
        roots = roots[np.abs(roots[:, 0] + .35 * roots[:, 1]) > 15.]
        area = rng.uniform(35., 140., len(roots))
        height = rng.uniform(8., 19., len(roots))
        x, y = np.meshgrid(np.arange(-80., 80., 2), np.arange(-80., 80., 2))
        points = np.stack((x.ravel(), y.ravel()), axis=-1)
        results = []
        for offset in (np.array([0., 0.]), np.array([1.5, 3.]), np.array([3., 3.])):
            plan = CrownPlan(roots + offset, area)
            bounds = shapely.box(*([-480., -480., 480., 480.] + np.tile(offset, 2)))
            envelope = plan.envelope(height, bounds)
            lighting = rooted_lighting(envelope, (0.67, 0.69, 0.23), 1.4)[0]
            centres = ((points + offset - envelope.transform[:2]) / CROWN_ENVELOPE_TEXEL_M - .5).T[::-1]
            results.append(map_coordinates(lighting[..., 0], centres, order=1))
        for shifted in results[1:]:
            self.assertLess(np.sqrt(np.mean((shifted - results[0])**2)), .087)
        self.assertGreater(np.std(results[0]), .18)

    def test_rooted_floor_shadow_moves_along_the_beam_and_follows_ground_grade(self):
        roots = np.array([[3., 3.]])
        area = np.array([60.])
        plan = CrownPlan(roots, area)
        bounds = shapely.box(-440, -440, 440, 440)
        beam = (0.8, 0., 0.6)

        def project(grade, direction):
            floor = CrownFloor(area, np.array([grade]))
            envelope = plan.envelope(np.array([15.]), bounds, floor=floor)
            _, loss = rooted_lighting(envelope, direction, 1.4)
            self.assertTrue(np.all(loss[..., 0] <= loss[..., 3]))
            np.testing.assert_array_equal(loss[0], 0.)
            x = envelope.transform[0] + (np.arange(envelope.shape[1]) + 0.5) * CROWN_ENVELOPE_TEXEL_M
            profile = loss[..., 0].sum(axis=0)
            return np.dot(x, profile) / profile.sum()

        east = project((0., 0.), beam)
        west = project((0., 0.), (-beam[0], 0., beam[2]))
        self.assertAlmostEqual(east, 3 - 0.60 * 15 * 0.8 / 0.6, places=5)
        self.assertAlmostEqual(west, 3 + 0.60 * 15 * 0.8 / 0.6, places=5)
        self.assertLess(project((0.3, 0.), beam), east)

    def test_rooted_floor_shadow_uses_unresolved_seasonal_crown_area(self):
        roots = np.array([[0., 3.], [9000., 3.]])
        view = CrownView(np.zeros(3), lambda xy: 0.18 * xy[:, 0] + 0.25 * xy[:, 1])
        summer = crown_floor(roots, np.ones(2), np.full(2, 48.), view, 900., 42., 1.)
        winter = crown_floor(roots, np.ones(2), np.full(2, 48.), view, 900., 42., 0.)
        np.testing.assert_array_equal(summer.unresolved_area, [0., 48.])
        self.assertLess(winter.unresolved_area[1], summer.unresolved_area[1])
        np.testing.assert_allclose(summer.grade[1], [0.18, 0.25])

    def test_regional_crown_material_uses_the_complement_of_drawn_roots(self):
        xy = np.array([[12.1234567, 0.], [18., 3.], [44., -2.]])
        area = np.array([45., 65., 52.])
        full = CrownPlan(xy, area).cover(shapely.box(-600., -600., 600., 600.))
        batches = [(("oak", 1), np.column_stack((xy[:1], [50.], [0.], [1.])).astype(np.float32))]
        absent = omitted_crown_roots(xy, batches)
        np.testing.assert_array_equal(absent, [False, True, True])
        query = np.array([[[[12., 0.], [18., 3.]], [[24., 3.], [44., 2.]]]])
        material = full.weighted(absent).samples(query)
        retained, _ = full.weighted(~absent).samples(query)
        combined, _ = full.samples(query)
        np.testing.assert_allclose(material[0] + retained, combined)

        optics = WoodlandOptics(.8, np.ones(4), np.ones(4), 1.)
        density = np.full((1, 2, 2), 160, dtype=np.uint8)
        canopy, _, _ = sampled_woodland(
            density, np.ones_like(density, dtype=bool), optics, 0.2,
            rooted=material, rooted_is_omitted=True, stocked_depth=1.0,
        )
        np.testing.assert_allclose(canopy, -np.expm1(-material[0]).mean(axis=(1, 2)))

    def test_crown_field_keeps_the_same_gaps_when_the_geographic_origin_moves(self):
        area = np.array([65., 32., 83.])
        height = np.array([11., 8., 17.])
        roots = np.array([[3., 2.], [19., -5.], [32., 14.]])
        points = np.array([[3., 2.], [12., 1.], [23., 8.], [32., 14.], [90., 90.]])
        boundary = np.asarray(shapely.box(-550., -550., 550., 550.).exterior.coords)

        def earth(xy, lat, lon):
            longitude, latitude = (xy / metres_at(lat) + (lon, lat)).T
            longitude = (longitude + 180) % 360 - 180
            return ecef(latitude, longitude, 0)

        def sample(latitude, longitude, earth_roots, earth_points, earth_boundary):
            anchor = ecef(latitude, longitude, 0)
            horizontal = axes(latitude, longitude)[:2].T
            xy = (earth_points - anchor) @ horizontal
            coverage = shapely.Polygon((earth_boundary - anchor) @ horizontal)
            plan = CrownPlan((earth_roots - anchor) @ horizontal, area)
            cover, weight = plan.cover(coverage).samples(xy)
            depth, area_height = plan.moments(xy, CROWN_ENVELOPE_RADIUS_M, height)
            return np.stack((cover, weight, depth, area_height))

        origins = [(7.7, -8.3), (78.0, 179.9999)]
        for lat, lon in origins:
            with self.subTest(lat=lat, lon=lon):
                patch = tuple(earth(xy, lat, lon) for xy in (roots, points, boundary))
                moved_lon, moved_lat = np.array([637.35, -917.9]) / metres_at(lat) + (lon, lat)
                moved_lon = (moved_lon + 180) % 360 - 180
                original = sample(lat, lon, *patch)
                shifted = sample(moved_lat, moved_lon, *patch)
                np.testing.assert_allclose(original, shifted, rtol=4e-8, atol=2e-7)
                np.testing.assert_array_equal(shifted[[0, 2, 3], -1], 0.)

    def test_thinned_geometry_and_material_have_the_same_expected_closure(self):
        closure = np.array([0, 0.15, 0.5, 0.85, 1])[:, None]
        unresolved = np.linspace(0, 1, 11)
        geometry = unresolved_canopy_cover(closure, 1 - unresolved)
        material = unresolved_canopy_cover(closure, unresolved)
        combined = geometry + (1 - geometry) * material
        np.testing.assert_allclose(combined, np.broadcast_to(closure, combined.shape), atol=1e-12)

        distance = np.linspace(1700., 7500., 21)
        camera_path = canopy_ray_path(1000. / np.hypot(distance, 1000.), 1.62, 0.12)
        unresolved = unresolved_woodland_share(np.hypot(distance, 1000.), 720, coverage_distance=distance)
        depth = ordinary_crown_depth()
        stocking = np.full((len(distance), 2, 2), 255, dtype=np.uint8)
        optics = WoodlandOptics(np.ones(4), np.ones(4), 0.8, 0.75)
        material, _, nadir = sampled_woodland(
            stocking, stocking > 0, optics, unresolved, stocked_depth=depth,
            view_path=camera_path[:, None, None],
        )
        geometry = -np.expm1(-depth * optics.area_ratio * camera_path * (1 - unresolved))
        np.testing.assert_allclose(geometry + (1 - geometry) * material, -np.expm1(-depth * optics.area_ratio * camera_path))
        np.testing.assert_allclose(nadir, -np.expm1(-depth * optics.area_ratio * unresolved))

    def test_leaf_loss_reaches_both_woodland_maps_without_changing_spruce(self):
        source = SimpleNamespace(lat=38.75, lon=-77.1, metres=np.array([87000, 111000]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        bounds = (7500, -600, 9800, 600)
        woods = shapely.box(*bounds)
        stands = (("oak", shapely.box(7500, -600, 8650, 600)),
                  (abies.SPECIES, shapely.box(8650, -600, 9800, 600)))
        summer, dormant = (
            rasterize_cover(
                [(COVER_CODES["wood"], woods)], bounds, size=64, woodland_stands=stands,
                source=source, vegetation_prior=prior, focal=770, deciduous_leaf_area=area,
            )
            for area in (1, 0)
        )
        self.assertFalse(np.array_equal(summer.pixels[32, 20], dormant.pixels[32, 20]))
        np.testing.assert_allclose(dormant.pixels[32, 20, :3], dormant.regional.pixels[32, 20, :3], atol=1)
        np.testing.assert_array_equal(summer.pixels[32, 57], dormant.pixels[32, 57])
        np.testing.assert_array_equal(summer.regional.pixels[32, 57], dormant.regional.pixels[32, 57])
        self.assertGreater(summer.woodland_profile[32, 20, 0], dormant.woodland_profile[32, 20, 0])
        np.testing.assert_array_equal(summer.woodland_profile[32, 57], dormant.woodland_profile[32, 57])

    def test_observed_cover_changes_both_woodland_maps_and_retains_mapped_water(self):
        source = SimpleNamespace(lat=48.6, lon=8.2, metres=np.array([73000, 111000]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        grid = (0.005, 0, 8.16, 0, -0.005, 48.76)
        shape = (64, 64)
        cells = np.broadcast_to(np.where(np.arange(64) < 33, 0., 70.), shape)
        structure = ForestStructure(grid, np.full(shape, 20.0), cells)
        area = shapely.box(7500, -600, 9800, 600)
        water = shapely.box(7600, -75, 7900, 75)
        cover = rasterize_cover(
            [(COVER_CODES["wood"], area), (COVER_CODES["water"], water)], area.bounds, size=64,
            source=source, vegetation_prior=prior, focal=770, forest_structure=structure,
            woodland_stands=((abies.SPECIES, area),),
        )
        # At this distance the material accounts for all crown cover.
        self.assertEqual(cover.regional.pixels[32, 20, 3], 255)
        np.testing.assert_allclose(
            cover.pixels[32, 20, :3], cover.regional.pixels[32, 20, :3], atol=1,
        )
        np.testing.assert_allclose(
            cover.pixels[32, 57, :3], cover.regional.pixels[32, 57, :3], atol=1,
        )
        self.assertGreater(cover.pixels[32, 20, 0], cover.pixels[32, 57, 0])
        self.assertEqual(cover.regional.pixels[32, 8, 3], 0)
        np.testing.assert_array_equal(cover.pixels[32, 8], material_pixel("distant terrain"))

    def test_surveyed_crowns_supply_colour_without_painting_over_openings(self):
        source = SimpleNamespace(lat=48.6, lon=8.2, metres=np.array([73000, 111000]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        woods = shapely.box(-5000, 0, 5000, 4000)
        water = shapely.box(1000, 2200, 2000, 3100)
        opening = shapely.box(2000, 2200, 3000, 3100)
        cover = rasterize_cover(
            [(COVER_CODES["wood"], woods), (COVER_CODES["water"], water)],
            (-6000, -4000, 6000, 4000), size=120,
            woodland_stands=((abies.SPECIES, shapely.box(0, 0, 5000, 4000)),),
            woodland_openings=opening, source=source, vegetation_prior=prior, focal=770,
        )
        # Equal distances put both species in the same transition band. A spruce
        # stand has a smaller horizontal crown footprint than the default mix.
        row, untyped, spruce = 70, 36, 83
        self.assertGreater(cover.regional.pixels[row, spruce, 3], cover.regional.pixels[row, untyped, 3])
        self.assertFalse(np.array_equal(cover.pixels[row, spruce], cover.pixels[row, untyped]))
        self.assertEqual(cover.regional.pixels[100, 75, 3], 0)
        self.assertEqual(cover.regional.pixels[100, 85, 3], 0)

    def test_filtered_layers_keep_gaps_and_mix_seasonal_optics(self):
        weights = visible_fractions([0.5, 0.5, 0.5, 0.5])
        np.testing.assert_allclose(weights, (0.5, 0.25, 0.125, 0.0625, 0.0625))
        self.assertAlmostEqual(weights.sum(), 1.0)
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        green, _ = filtered_vegetation_surface("grass", SURFACES["ground"], prior, 0, 48)
        cured, _ = filtered_vegetation_surface("grass", SURFACES["ground"], prior, 1, 48)
        self.assertGreater(green[1], green[0])
        self.assertGreater(cured[0] / cured[1], green[0] / green[1])

    def test_taller_observed_spruce_keeps_its_crowns_longer(self):
        source = SimpleNamespace(lat=48.6, lon=8.2, metres=np.array([73000, 111000]))
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        grid = (0.005, 0, 8.04, 0, -0.005, 48.76)
        structure = ForestStructure(grid, np.full((64, 64), 26.0), np.full((64, 64), 60.0))
        wood = shapely.box(-3500, -2000, 3500, 2000)
        options = {
            "size": 64, "source": source, "vegetation_prior": prior, "focal": 770,
            "woodland_stands": ((abies.SPECIES, wood),),
        }
        old, fitted = [
            rasterize_cover(
                [(COVER_CODES["wood"], wood)], (-4000, -4000, 4000, 4000),
                forest_structure=evidence, **options,
            )
            for evidence in (None, structure)
        ]
        self.assertLess(fitted.regional.pixels[32, 54, 3], old.regional.pixels[32, 54, 3])
        self.assertEqual(fitted.regional.pixels[2, 54, 3], 0)

    def test_spruce_shoot_optics_continue_into_the_forest_mix(self):
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        weights = vegetation_fractions("wood", prior, wood_species=abies.SPECIES)
        needle = abies.MATERIALS[abies.FOLIAGE]
        shoots = abies.MATERIALS[abies.CROWN]
        self.assertLess(shoots.specular, needle.specular)
        self.assertGreater(shoots.roughness, needle.roughness)
        self.assertTrue(np.all(np.asarray(shoots.colour) < needle.colour))

        ground = SURFACES["forest floor"]
        observed, _ = filtered_vegetation_surface(
            "wood", ground, prior, 0, 48, wood_species=abies.SPECIES,
        )
        self.assertGreater(weights[0], vegetation_fractions("wood", prior)[0])
        self.assertGreater(weights[-1], 0)
        with patch.dict(SURFACES, {abies.CROWN: ((0, 0, 0), shoots.roughness)}):
            understory, _ = filtered_vegetation_surface(
                "wood", ground, prior, 0, 48, wood_species=abies.SPECIES,
            )
        np.testing.assert_allclose(observed - understory, weights[0] * np.asarray(shoots.colour))

    def test_sparse_atlas_class_transfers_only_its_plant_fraction(self):
        source = SimpleNamespace(lat=39.0, lon=-106.9, metres=np.array([86600, 111000]))
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.full(len(lat), 60), np.zeros(len(lat))),
        )
        dry = GroundVegetationPrior(0.14, 0, 0.019, 0.82, 0.14)
        humid = GroundVegetationPrior(1, 0.075, 0.50, 0.16, 0.84)
        amounts = []
        for prior in (dry, humid):
            cover = rasterize_cover(
                [
                    (COVER_CODES["bare rock"], shapely.box(3200, -1000, 4800, 1000)),
                    (COVER_CODES["grass"], shapely.box(5200, -1000, 6800, 1000)),
                ],
                (0, -4000, 8000, 4000), size=80,
                source=source, atlas=atlas, vegetation_prior=prior, focal=800,
            )
            amount = vegetation_fractions(SPARSE_VEGETATION, prior)[:-1].sum()
            amounts.append(amount)
            self.assertLessEqual(amount, 0.1 + 1e-12)
            opacity = cover.regional.pixels[40, 24, 3]
            self.assertEqual(opacity, min(round(255 * amount), 25))
            foliage, roughness = filtered_vegetation_surface(
                SPARSE_VEGETATION, None, prior, prior.straw, source.lat,
            )
            np.testing.assert_allclose(cover.regional.pixels[40, 24, :3], opacity * foliage, atol=1)
            self.assertAlmostEqual(cover.regional.roughness[40, 24], opacity * roughness, delta=1)
            self.assertEqual(cover.regional.pixels[40, 40, 3], 0)
            self.assertEqual(cover.regional.pixels[40, 60, 3], 255)
            np.testing.assert_array_equal(cover.pixels[40, 40], material_pixel("bare rock"))
        self.assertGreater(amounts[0], 0)
        self.assertLess(amounts[0], amounts[1])

    def test_atlas_gaps_receive_vegetation_and_woodland_fades_after_open_cover(self):
        source = SimpleNamespace(lat=0, lon=0, metres=np.array([111319.49, 110574.28]))
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.full(len(lat), 30), np.zeros(len(lat))),
        )
        prior = GroundVegetationPrior(0.88, 0.075, 0.26, 0.4, 0.84)
        opening = shapely.box(7100, 1100, 7700, 1900)
        woodland = shapely.box(500, 600, 15000, 4000).difference(opening)
        lake = shapely.box(8000, 4800, 12200, 9400)
        cover = rasterize_cover(
            [(COVER_CODES["wood"], woodland), (COVER_CODES["water"], lake)],
            (0, 0, 16000, 12000), size=128,
            source=source, atlas=atlas, vegetation_prior=prior, focal=880,
        )
        region = cover.regional

        def sample(product, x, y):
            west, south, sx, sy = product.transform
            h, w = product.pixels.shape[:2]
            return product.pixels[int((y - south) * sy * h), int((x - west) * sx * w)]

        self.assertEqual(sample(region, 900, 900)[3], 0)
        self.assertGreater(sample(region, 4000, 2000)[3], 0)
        self.assertLess(sample(region, 4000, 2000)[3], 255)
        self.assertEqual(sample(region, 10000, 2200)[3], 255)
        self.assertEqual(sample(region, 4500, 5500)[3], 255)
        self.assertEqual(sample(region, 7400, 1500)[3], 0)
        self.assertEqual(sample(region, 10000, 7000)[3], 0)
        np.testing.assert_array_equal(sample(cover, 7400, 1500), material_pixel("distant terrain"))
        self.assertFalse(np.array_equal(sample(cover, 4500, 5500), material_pixel("distant terrain")))

    def test_observed_minerals_replace_broad_cover_and_preserve_openings(self):
        pan = shapely.box(1, 1, 18, 15).difference(shapely.box(4, 3, 9, 8))
        island = shapely.box(5, 4, 8, 7)
        cover = rasterize_cover(
            [(COVER_CODES["wetland"], shapely.box(0, 0, 20, 20))],
            (0, 0, 20, 20), size=40,
            mineral_footprints=((SALT_CRUST, pan), (WEATHERED_GRANITE, island)),
        )
        for x, y, surface in ((13, 13, SALT_CRUST), (6, 5, WEATHERED_GRANITE)):
            colour, roughness = SURFACES[surface]
            np.testing.assert_array_equal(
                cover.pixels[2 * y, 2 * x], np.rint(255 * np.asarray((*colour, roughness))),
            )
        np.testing.assert_array_equal(cover.pixels[13, 17], material_pixel("wetland"))
        np.testing.assert_array_equal(cover.pixels[34, 31], material_pixel("wetland"))

    def test_surveyed_sand_keeps_unrelated_sand_its_original_colour(self):
        features = [(COVER_CODES["sand"], shapely.box(1, 1, 19, 19))]
        cover = rasterize_cover(
            features,
            (0, 0, 20, 20),
            size=40,
            sand_material="gypsum sand",
            sand_footprint=shapely.box(6, 6, 12, 12),
        )
        colour, roughness = SURFACES["gypsum sand"]
        gypsum = np.rint(255 * np.asarray((*colour, roughness)))
        np.testing.assert_array_equal(cover.pixels[18, 18], gypsum)
        np.testing.assert_array_equal(cover.pixels[30, 30], material_pixel("sand"))

    def test_coverage_uses_world_axis_order_and_keeps_a_clearance(self):
        woodland = shapely.box(-5, 2, 16.37, 15).difference(shapely.box(8, 7, 11, 12))
        features = [woodland, shapely.box(17, 11, 23, 19), shapely.box(9, 8, 11, 10)]
        cover = rasterize_cover(
            [(COVER_CODES["wood"], shape) for shape in features],
            (0, 0, 20, 20),
            size=128,
        )

        np.testing.assert_allclose(cover.transform, (0, 0, 0.05, 0.05))
        self.assertEqual(cover.pixels.dtype, np.uint8)
        forest, plain = material_pixel("wood"), material_pixel("distant terrain")
        for y, x, material in (
            (25, 64, forest),
            (68, 57, plain),
            (60, 60, forest),
            (108, 120, forest),
            (120, 64, plain),
        ):
            np.testing.assert_array_equal(cover.pixels[y, x], material)
        pixels = cover.pixels[..., 2]
        self.assertTrue(np.any((pixels > forest[2]) & (pixels < plain[2])))
        calculated_area = (plain[2] - pixels.mean()) * 400 / (plain[2] - forest[2])
        domain = shapely.box(0, 0, 20, 20)
        expected = shapely.union_all(features).intersection(domain)
        supersample_diagonal = np.sqrt(2) * 20 / (2 * len(cover.pixels))
        boundary_band = expected.boundary.buffer(supersample_diagonal)
        self.assertAlmostEqual(
            calculated_area,
            expected.area,
            delta=boundary_band.intersection(domain).area,
        )

    def test_openings_reveal_underlying_land_use_and_edges_filter_properties(self):
        field = shapely.box(0, 0, 18.5, 18)
        rock = shapely.box(4, 4, 14, 14).difference(shapely.box(7, 8, 10, 11))
        cover = rasterize_cover(
            [(COVER_CODES["bare rock"], rock), (COVER_CODES["dry crop"], field)],
            (0, 0, 20, 20),
            size=80,
        )
        np.testing.assert_array_equal(cover.pixels[23, 23], material_pixel("bare rock"))
        np.testing.assert_array_equal(cover.pixels[35, 35], material_pixel("dry crop"))
        np.testing.assert_array_equal(
            cover.pixels[0, 35], material_pixel("distant terrain")
        )
        edges = cover.pixels[37, 70:77]
        field_pixel = material_pixel("dry crop")
        plain_pixel = material_pixel("distant terrain")
        midpoint = (plain_pixel + field_pixel) / 2
        self.assertTrue(np.any(np.max(abs(edges - midpoint), axis=1) <= 1))

    def test_mapped_crops_keep_repeated_feature_ids_in_the_same_palette(self):
        self.assertEqual(
            cover_material(
                "landcover", {"class": "farmland", "subclass": "vineyard"}, 2
            ),
            "vineyard",
        )
        self.assertEqual(
            cover_material("landcover", {"class": "rock", "subclass": "scree"}), "scree"
        )
        keys = [
            cover_material("landcover", {"class": "farmland"}, feature)
            for feature in range(1, 22)
        ]
        self.assertEqual(set(keys), {"green crop", "dry crop", "field soil"})
        self.assertEqual(
            keys[17], cover_material("landcover", {"class": "farmland"}, 18)
        )
