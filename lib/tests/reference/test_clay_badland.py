from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.terrain.clay_badland import (
    ClayBadland,
    channel_incisions,
    contributing_area,
    drainage_guide,
)
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.geometry_products import LocalGeometry


class ClayBadlandTest(TestCase):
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
        refined = plan.refine(source, local, 24)
        sample = indexed_surface_elevations(refined["ground"])
        stations = np.array(((-19.5, 0), (-0.98, 0), (0.98, 0), (1.18, 0), (2, 0), (10, 0)))
        result = sample(stations)
        np.testing.assert_allclose(result[:4], 2.0)
        self.assertGreater(result[4], -2.0)
        self.assertLess(result[4], 2.0)
        self.assertAlmostEqual(result[5], -2.0)
        self.assertNotIn("unpaved path", refined)
