from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.terrain.clay_badland import (
    CELLS_PER_DEGREE,
    ClayBadland,
    channel_incisions,
    regional_clay_reflectance,
)
from outshine.terrain.drainage import (
    added_ponding_depth,
    contributing_area,
    drainage_guide,
    spill_elevations,
)
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.land_cover import CLAY_FOOTPATH
from outshine.terrain.open_trails import OBSERVED_GRAVEL_TRAIL
from outshine.vegetation.landscape_cover import LandscapeCover
from outshine.world.geometry_products import LocalGeometry


class ClayBadlandTest(TestCase):
    def test_regional_clay_retains_detailed_texels_and_fades_at_exposure_edges(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.full(2, float(CELLS_PER_DEGREE)))
        pixels = np.broadcast_to(np.array([80, 40, 27, 240], dtype="u1"), (2, 2, 4))
        near = LandscapeCover(pixels, (0., 0., .5, .5), frozenset(("ground",)))
        bounds = np.array(((-60, -40), (60, 40)))
        footprint = shapely.box(-50, -40, 50, 40)
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.full((len(lat), len(lon)), 30), None),
        )
        exposed = regional_clay_reflectance(source, bounds, footprint, near, None, 2226)
        grass = regional_clay_reflectance(source, bounds, footprint, near, atlas, 2226)
        x, y = np.rint(-np.array(grass.transform[:2])).astype(int)

        np.testing.assert_array_equal(grass.pixels[y:y + 2, x:x + 2], pixels)
        self.assertEqual(grass.pixels[y, x - 55, 3], 0)
        self.assertGreater(grass.pixels[y, x - 46, 3], 0)
        self.assertLess(grass.pixels[y, x - 46, 3], grass.pixels[y, x - 14, 3])
        self.assertEqual(grass.pixels[y, x - 14, 3], exposed.pixels[y, x - 14, 3])
        self.assertLess(grass.pixels[y, x - 14, 0], exposed.pixels[y, x - 14, 0])
        self.assertIn("bare rock with lichen", grass.materials)

    def test_applies_clay_to_native_tread_without_replacing_gravel_or_geometry(self):
        xy = np.array(((0., 0.), (0.5, 0.), (0., 0.25)))
        points = np.vstack([xy + (x, 0) for x in (-3., -0.5, 2., 7.)])
        vertices = np.column_stack((points, np.arange(len(points))))
        faces = np.arange(len(points)).reshape(-1, 3)
        native = shapely.union_all((shapely.box(-4, -1, 0.5, 1), shapely.box(6, -1, 8, 1)))
        prior = TerrainExposure(np.zeros((2, 2)), np.zeros(2), np.full(2, 0.2))
        plan = ClayBadland(shapely.box(-4, -1, 4, 1), prior, None)
        draws = (
            ("unpaved path", vertices, faces[[0, 2, 3]]),
            (OBSERVED_GRAVEL_TRAIL, vertices, faces[[1]]),
        )

        batches = {}
        for name, points, triangles in plan.trail_draws(draws, vertices, native):
            self.assertIs(points, vertices)
            batches[name] = triangles
        np.testing.assert_array_equal(batches[CLAY_FOOTPATH], faces[[0]])
        np.testing.assert_array_equal(batches[OBSERVED_GRAVEL_TRAIL], faces[[1]])
        np.testing.assert_array_equal(batches["unpaved path"], faces[[2, 3]])

    def test_depressions_fill_at_the_lowest_reachable_outlet(self):
        terrain = np.full((5, 9), np.nan, order="F")
        terrain[1:4, 1:8] = -1
        terrain[1:4, 4] = 5
        terrain[2, [0, 8]] = [3, 2]
        expected = np.full_like(terrain, np.inf)
        expected[1:4, 1:4] = expected[2, 0] = 3
        expected[1:4, 5:8] = expected[2, 8] = 2
        expected[1:4, 4] = 5
        np.testing.assert_array_equal(spill_elevations(terrain), expected)
        terrain[2, 8] = 7
        expected[2, 8] = 7
        expected[1:4, 5:8] = 5
        np.testing.assert_array_equal(spill_elevations(terrain), expected)

    def test_flat_drainage_ties_follow_row_major_indices(self):
        terrain = np.zeros((5, 6))
        receivers = np.full(terrain.shape, -1, dtype=np.int32)
        filled = spill_elevations(terrain, receivers=receivers)
        np.testing.assert_array_equal(filled, terrain)
        indices = np.arange(terrain.size).reshape(terrain.shape)
        np.testing.assert_array_equal(receivers[1:-1, 1:-1], indices[:-2, :-2])
        self.assertTrue((receivers[[0, -1], :] == -1).all())
        self.assertTrue((receivers[:, [0, -1]] == -1).all())

    def test_corner_contact_does_not_drain_a_blocked_cell(self):
        terrain = np.full((3, 3), np.inf)
        terrain[0, 0] = 1.0
        terrain[1, 1] = 0.0
        self.assertEqual(spill_elevations(terrain)[1, 1], np.inf)
        terrain[0, 1] = 2.0
        self.assertEqual(spill_elevations(terrain)[1, 1], 1.0)

    def test_area_follows_downhill_and_interior_pit_drains_to_an_outlet(self):
        slope = np.broadcast_to(-np.arange(8)[:, None], (8, 6))
        np.testing.assert_allclose(
            contributing_area(slope, np.array([2.0, 2.0]))[-1], 32.0,
        )
        pit = slope.copy()
        pit[3, 3] = -19
        filled = drainage_guide(pit)
        np.testing.assert_array_equal(filled[[0, -1]], pit[[0, -1]])
        self.assertGreater(filled[3, 3], filled[4, 3])
        self.assertLess(filled[3, 3], filled[2, 3])

    def test_ponding_check_reads_bounded_batches_for_one_continuous_basin(self):
        def before(xy):
            self.assertLessEqual(len(xy), 4)
            return np.ones(len(xy))

        def after(xy):
            return before(xy) - 0.25 * np.all(xy == [1, 1], axis=1)

        with patch("outshine.terrain.drainage.SURFACE_QUERY_LIMIT", 4):
            depth = added_ponding_depth(
                before,
                after,
                shapely.box(0, 0, 2, 2),
                shapely.Polygon(),
                pitch_m=1,
                margin_m=1,
                max_samples=25,
            )
        self.assertEqual(depth, 0.25)

    def test_incision_follows_the_valley_and_preserves_interfluves(self):
        x, y = np.meshgrid(np.arange(-32, 33), np.arange(52))
        height = 0.14 * x**2 - 0.27 * y
        field = channel_incisions(height, np.array([1.5, 1.5]))
        self.assertLess(field[30, 32], -3.0)
        self.assertEqual(field[30, 5], 0)
        self.assertTrue(np.all(field <= 0))
        self.assertGreaterEqual(field.min(), -7.5)

    def test_inferred_field_stays_fixed_when_the_local_origin_moves(self):
        origin = np.array((-75.17, 3.23))
        metres = np.array((111_000., 110_500.))
        bounds = np.array(((-38, -36), (42, 44))) / metres + origin
        xy = np.stack(np.meshgrid(np.arange(-24, 25, 3), np.arange(-22, 29, 3)), axis=-1)
        xy = xy.reshape(-1, 2)

        def samples(offset, datum):
            lon, lat = origin + offset / metres
            source = SimpleNamespace(
                lon=lon, lat=lat, metres=metres, datum=datum,
                height=lambda xy: 448 + 0.08 * (xy[:, 0] + offset[0])**2
                - 0.21 * (xy[:, 1] + offset[1]) - datum,
            )
            habitat = shapely.box(*((bounds - origin) * metres - offset).ravel())
            plan = ClayBadland.build(source, bounds, habitat, 2226)
            return plan.incision.sample(xy - offset)

        first = samples(np.zeros(2), 448)
        shifted = samples(np.array((14., -12.)), 460)
        self.assertLess(first.min(), -1)
        np.testing.assert_allclose(first, shifted, atol=2e-8)

    def test_rectangular_route_keeps_its_fitted_height_through_deep_cuts(self):
        def mesh(west, east):
            return (
                np.array(((west, -20, 2), (east, -20, 2), (east, 20, 2), (west, 20, 2))),
                np.array(((0, 1, 2), (0, 2, 3))),
            )

        source = SimpleNamespace(lon=-75.17, lat=3.23, datum=450.0, metres=np.array([111_000., 110_500.]))
        local = LocalGeometry()
        local.geometry.update({"ground": mesh(-20, 20), "unpaved path": mesh(-1, 1)})
        prior = TerrainExposure(np.full((65, 65), -4.0), np.array((-32.0, -32.0)), np.ones(2))
        plan = ClayBadland(shapely.box(-18, -18, 18, 18), prior, None)
        refined = plan.refine(
            source, local, 24, projection_origin=np.zeros(2), focal=870, altitude_m=1.65,
        )
        sample = indexed_surface_elevations(refined["ground"])
        stations = np.array(((-19.5, 0), (-0.98, 0), (0.98, 0), (1.18, 0), (2, 0), (10, 0)))
        result = sample(stations)
        np.testing.assert_allclose(result[:4], 2.0)
        self.assertGreater(result[4], -2.0)
        self.assertLess(result[4], 2.0)
        self.assertAlmostEqual(result[5], -2.0)
        self.assertNotIn("unpaved path", refined)

    def test_coarse_mesh_resolves_a_slope_break_on_the_world_raster(self):
        source = SimpleNamespace(
            lon=-75.170009, lat=3.23, datum=450.0, metres=np.array([111_000., 110_500.]),
        )
        pitch = source.metres / CELLS_PER_DEGREE
        crease = (-75.17 - source.lon) * source.metres[0]
        offsets = np.arange(-24, 25) * pitch[0]
        row = -4 + 0.06 * abs(offsets)
        prior = TerrainExposure(
            np.broadcast_to(row, (49, 49)), np.array([crease, 0]) - 24 * pitch, pitch,
        )
        local = LocalGeometry()
        local.geometry["ground"] = (
            np.array(((-20., -20., 2.), (20., -20., 2.), (20., 20., 2.), (-20., 20., 2.))),
            np.array(((0, 1, 2), (0, 2, 3))),
        )
        plan = ClayBadland(shapely.box(-18, -18, 18, 18), prior, None)
        refined = plan.refine(
            source, local, 24, projection_origin=np.zeros(2), focal=870, altitude_m=1000,
        )
        stations = np.column_stack((crease + np.linspace(-1, 1, 11), np.ones(11)))
        sample = indexed_surface_elevations(refined["ground"])
        np.testing.assert_allclose(sample(stations), 2 + prior.sample(stations), atol=1e-8)
