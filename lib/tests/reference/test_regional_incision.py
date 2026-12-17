import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.terrain.drainage import contributing_area, drainage_guide
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.lattice import lattice
from outshine.terrain.regional_incision import (
    RegionalIncision,
    bedding_recession,
    protect_regional_relief,
    regional_channels,
    regional_hillslope_relief,
)
from outshine.water.water_surface import WaterBody
from outshine.world.regional import TerrainSeam, tile_surface


class RegionalIncisionTest(unittest.TestCase):
    def test_tributaries_taper_at_the_head_and_keep_the_main_channel_depth(self):
        area = np.full((38, 40), 25.0)
        area[5:31, 10] = np.geomspace(150.0, 700.0, 26)
        area[30, 10:31] = 700.0
        area[25:, 30] = 14_000.0
        area[8:30, 18] = np.geomspace(45.0, 145.0, 22)
        pitch = np.full(2, 5.0)
        main = {
            "minimum_catchment_m2": 1400,
            "maximum_depth_m": 20.0,
            "half_width_m": (11.0, 36.0),
        }
        tributaries = {
            "minimum_catchment_m2": 150,
            "maximum_depth_m": 6.5,
            "half_width_m": (8.5, 17.0),
        }
        base = regional_channels(area, pitch, main)
        refined = regional_channels(area, pitch, main | {"tributaries": tributaries})
        self.assertEqual(refined[33, 30], base[33, 30])
        self.assertEqual(refined[15, 2], 0)
        self.assertLess(refined[5, 10], 0.01)
        self.assertGreater(refined[25, 10], 1.0)
        self.assertGreater(refined[30, 18], 2.0)
        self.assertLess(refined[25, 10], base[33, 30])
        rills = {
            "minimum_catchment_m2": 45,
            "maximum_depth_m": 3.0,
            "half_width_m": (6.0, 9.0),
            "v_section": True,
        }
        fine = regional_channels(area, pitch, main | {"tributaries": tributaries, "rills": rills})
        self.assertEqual(fine[33, 30], base[33, 30])
        self.assertEqual(fine[20, 22], 0)
        self.assertGreater(fine[22, 18], refined[22, 18] + 0.30)
        self.assertGreater(fine[22, 18], fine[22, 19])

    def test_bedding_ledge_recesses_the_softer_side_of_each_contact(self):
        height = np.array([14., 20., 23., 29., 37., 40., 44., 57., 61., 63.])
        centres = np.array([10., 30., 50., 70.])
        recession = np.array([0.2, 0.8, 0.2, 0.2])
        relief = bedding_recession(height, centres, recession, reach_m=8, maximum_depth_m=4)
        np.testing.assert_array_equal(relief[[0, 1, 3, 5, 6, 7, 8, 9]], 0)
        self.assertGreater(relief[2], 2.0)
        self.assertGreater(relief[4], 2.0)
        self.assertLessEqual(relief.max(), 2.4 + 1e-12)

    def test_flat_samples_and_pinned_contacts_skip_unused_work(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.array([111000., 111000.]))
        xy = np.array([[20., 20.], [30., 30.], [40., 40.]])
        gradient = np.array([[0., 0.], [0.025, 0.], [0., 0.3]])
        with patch("outshine.terrain.regional_incision.patch_density", return_value=np.ones(1)) as noise:
            relief = regional_hillslope_relief(source, xy, gradient, 5.)
        self.assertGreater(relief[2], 0)
        np.testing.assert_array_equal(relief[:2], 0)
        for call in noise.call_args_list:
            self.assertEqual(call.args[1].shape, (1, 2))
        with patch("outshine.terrain.regional_incision.indexed_boundary_distance", side_effect=AssertionError):
            pinned = protect_regional_relief(
                xy, relief, (0, 0, 60, 60), 5, shapely.box(40, 40, 50, 50), 5,
            )
        np.testing.assert_array_equal(pinned, 0)
        with patch("outshine.terrain.regional_incision.patch_density", side_effect=AssertionError):
            skipped = regional_hillslope_relief(
                source, xy, gradient, 5., reserve=shapely.box(40, 40, 50, 50),
            )
        np.testing.assert_array_equal(skipped, pinned)

    def test_default_hillslope_bands_filter_unresolved_detail_and_follow_world_coordinates(self):
        metres = np.array((77800.0, 111132.0))
        source = SimpleNamespace(lon=100.0, lat=39.0, metres=metres)
        shifted = SimpleNamespace(lon=source.lon, lat=source.lat + 800 / metres[1], metres=metres)
        x, y = np.meshgrid(np.linspace(0, 400, 26), np.linspace(0, 400, 26))
        xy = np.column_stack((x.ravel(), y.ravel()))
        gradient = np.broadcast_to([0.48, 0.0], xy.shape)
        detail = regional_hillslope_relief(source, xy, gradient, 7)
        match = regional_hillslope_relief(shifted, xy - (0, 800), gradient, 7)
        planar = regional_hillslope_relief(source, xy, np.zeros_like(gradient), 7)
        unresolved = regional_hillslope_relief(source, xy, gradient, 1000)
        self.assertGreater(np.ptp(detail), 0.5)
        self.assertLess(np.abs(detail).max(), 3.07)
        np.testing.assert_allclose(match, detail, atol=1e-10)
        np.testing.assert_array_equal(planar, 0)
        np.testing.assert_array_equal(unresolved, 0)

    def test_the_regional_join_keeps_fine_seam_stations_off_the_rest_of_the_tile(self):
        def height(xy):
            return 0.7 * np.sin(xy[:, 0] * 2.0) * np.cos(xy[:, 1] * 2.0)

        radius = 15.0
        axis = np.linspace(-radius, radius, 27)
        source = SimpleNamespace(lat=0.0, lon=0.0, datum=0.0, metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: 0.1 * lon + 0.03 * lat)
        seam = TerrainSeam(lattice(axis, axis, height)[0], radius, ())
        bounds = np.array([[-100.0, 100.0], [100.0, -100.0]])
        with patch("outshine.world.regional.tile_rect", return_value=bounds):
            products, _ = tile_surface(
                source, {"tile": (14, 0, 0)}, dem, 300, radius, {}, (), (),
                seam, water_plan=(),
            )
        (_, vertices, faces), = products
        stations = np.linspace(-radius, radius, 311)
        boundary = np.concatenate([
            np.column_stack((stations, np.full_like(stations, side)))[:, order]
            for side in (-radius, radius) for order in ((0, 1), (1, 0))
        ])
        actual = indexed_surface_elevations((vertices, faces))(boundary)
        np.testing.assert_allclose(actual, seam.height(boundary), atol=1e-10)
        regional = vertices[faces]
        north = regional[regional[:, :, 1].min(axis=1) > 50]
        east_spacing = np.unique(north[:, :, 0])
        # The regular grid still spans this full tile beyond the join.
        np.testing.assert_array_equal(east_spacing, np.sort(np.r_[np.linspace(-100, 100, 65), -15, 15]))

    def test_scales_depth_with_contributing_area_and_preserves_interfluves(self):
        x, y = np.meshgrid(np.arange(-25, 26), np.arange(48))
        height = 0.14 * x**2 - 0.27 * y
        pitch = np.full(2, 5.0)
        area = contributing_area(drainage_guide(height), pitch)
        depth = regional_channels(
            area,
            pitch,
            {
                "minimum_catchment_m2": 600,
                "maximum_depth_m": 12,
                "half_width_m": (4, 20),
            },
        )
        self.assertGreater(depth[40, 25], depth[8, 25])
        self.assertEqual(depth[40, 2], 0)
        self.assertLessEqual(depth.max(), 12)

    def test_regional_grid_keeps_the_road_and_joins_on_the_fitted_surface(self):
        data = {
            "transportation": {
                "extent": 100,
                "features": [
                    {
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [(50, 0), (50, 100)],
                        },
                        "properties": {"class": "tertiary"},
                    }
                ],
            }
        }
        field = TerrainExposure(
            np.full((151, 151), -5.0), np.array((-20, -75)), np.ones(2)
        )
        relief = RegionalIncision(field, 5)
        metres = np.array((111319.0, 111132.0))
        source = SimpleNamespace(lat=0.0, lon=0.0, datum=0.0, metres=metres)
        dem = SimpleNamespace(sample=lambda lat, lon: 0.53 * metres[0] * lon - 0.02 * metres[1] * lat)
        variants = []
        with patch(
            "outshine.world.regional.tile_rect",
            return_value=np.array([[0, 50], [100, -50]]),
        ):
            for incision, default in ((None, False), (relief, False), (None, True)):
                products, _ = tile_surface(
                    source,
                    {"tile": (14, 0, 0)},
                    dem,
                    700,
                    25,
                    data,
                    (),
                    (),
                    water_plan=(),
                    regional_incision=incision,
                    natural_terrain_relief=default,
                )
                variants.append(products)
        roads = ([row[1:] for row in batch if row[0] == "road"] for batch in variants)
        for (first, a), (second, b), (third, c) in zip(*roads, strict=True):
            np.testing.assert_array_equal(a, b)
            np.testing.assert_array_equal(a, c)
            np.testing.assert_array_equal(first[a], second[b])
            np.testing.assert_array_equal(first[a], third[c])
        probes = np.array(((25.00001, 0), (36, 0), (80, 0), (99.99999, 0)))
        heights = [
            np.maximum.reduce(
                [
                    indexed_surface_elevations((v, f))(probes)
                    for name, v, f in batch
                    if name == "regional soil"
                ]
            )
            for batch in variants
        ]
        self.assertTrue(np.isfinite(heights).all())
        np.testing.assert_allclose(heights[1] - heights[0], [0, -5, -5, 0], atol=1e-5)
        np.testing.assert_allclose((heights[2] - heights[0])[[0, 3]], 0, atol=1e-5)
        self.assertGreater(abs(heights[2][2] - heights[0][2]), 0.05)

    def test_contact_fade_handles_a_water_footprint_and_a_shifted_origin(self):
        xy = np.array(((55, 0), (60, 0), (64, 0), (65, 0), (69, 0), (78, 0)))
        reserve = shapely.box(60, -7, 65, 7)
        field = np.full((160, 160), -5.0)
        prior = RegionalIncision(
            TerrainExposure(field, np.array((-20, -75)), np.ones(2)), 8
        )
        shifted = RegionalIncision(
            TerrainExposure(field, np.array((-20, -77)), np.ones(2)), 8
        )
        first = prior.displacement(xy, (0, -50, 100, 50), 25, reserve)
        second = shifted.displacement(
            xy - (0, 2),
            (0, -52, 100, 48),
            25,
            shapely.affinity.translate(reserve, yoff=-2),
        )
        np.testing.assert_allclose(first, second)
        np.testing.assert_allclose(first[1:4], 0)
        self.assertEqual(first[-1], -5)
        self.assertGreater(first[-2], first[-1])

    def test_regional_incision_retains_the_actual_water_plane_and_bank_contact(self):
        source = SimpleNamespace(lat=0.0, lon=0.0, datum=0.0, metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: 8 + 0.025 * lon - 0.02 * lat)
        water = WaterBody(shapely.box(80, -52, 130, 51), 0)
        field = TerrainExposure(
            np.full((151, 151), -5.0), np.array((-20, -75)), np.ones(2)
        )
        relief = RegionalIncision(field, 5)
        variants = []
        with patch(
            "outshine.world.regional.tile_rect",
            return_value=np.array([[0, 50], [100, -50]]),
        ):
            for incision in (None, relief):
                products, _ = tile_surface(
                    source,
                    {"tile": (14, 0, 0)},
                    dem,
                    700,
                    25,
                    {},
                    (),
                    (),
                    water_plan=(water,),
                    regional_incision=incision,
                )
                variants.append(products)
        planes = (
            [row[1:] for row in batch if row[0] == "regional water"]
            for batch in variants
        )
        for (first, a), (second, b) in zip(*planes, strict=True):
            np.testing.assert_array_equal(a, b)
            np.testing.assert_array_equal(first[a], second[b])
        probes = np.array(((45.0, 0), (79.4, 0)))
        elevations = [
            np.maximum.reduce(
                [
                    indexed_surface_elevations((v, f))(probes)
                    for name, v, f in batch
                    if name == "regional soil"
                ]
            )
            for batch in variants
        ]
        self.assertTrue(np.isfinite(elevations).all())
        np.testing.assert_allclose(elevations[1] - elevations[0], [-5, 0], atol=1e-8)
