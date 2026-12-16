"""Wind-shaped stems retain their procedural placement and lee direction."""

import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.geometry.geodesy import metres_at
from outshine.vegetation.plants.picea import rubens
from outshine.vegetation.wind_spruce import WindSpruce, ridge_habitat
from outshine.weather.climate_normals import ClimateSample


class FlagSpruceTests(unittest.TestCase):
    def test_cool_moist_ridges_only(self):
        normals = ClimateSample(
            annual_balance=np.array([1., 1., 1., 0.2]),
            warmest_temperature=np.array([15., 5., 26., 15.]),
        )
        np.testing.assert_array_equal(ridge_habitat(normals), [1., 0., 0., 0.])

    def test_upper_windward_limbs_are_stunted(self):
        for variant in range(rubens.VARIANTS):
            plan = rubens.wind_exposed_plan(variant).wood
            limbs = [plan.axis(path) for path in plan.children(())]
            scales = np.asarray(plan.levels[1].length_scales)
            upper = np.array([limb.parent_parameter >= 0.32 for limb in limbs])
            projection = np.array([limb.frame[0, 1] for limb in limbs])
            self.assertLess(scales[upper & (projection < -0.4)].max(), 0.13)
            self.assertGreater(scales[upper & (projection > 0.75)].mean(), 0.70)

    def test_geometry_detail_preserves_the_same_placement_and_orientation(self):
        trees = WindSpruce(
            np.array([[0, 0, 6]]), np.array([-0.26]), np.array([0]),
            np.array([1.15]), np.array([1.5]),
        )
        [near] = trees.batches(np.array([8.0, 0.0, 6.0]), 800)
        [far] = trees.batches(np.array([80.0, 0.0, 6.0]), 800)
        self.assertEqual(near[0], far[0])
        np.testing.assert_array_equal(near[3], far[3])
        self.assertGreater(len(near[2][rubens.FOLIAGE][1]), len(far[2][rubens.FOLIAGE][1]))

    def test_ridge_population_is_stable_and_clears_solved_reservations(self):
        def ridge(xy):
            return 32 * np.exp(-(xy[:, 0] / 26) ** 2)

        ground = np.array(((-290, -290, 28), (290, -290, 28), (290, 290, 28), (-290, 290, 28)))
        surfaces = {"ground": (ground, np.array(((0, 1, 2), (0, 2, 3))))}
        source = SimpleNamespace(
            lon=-78.0, lat=39.3, metres=metres_at(39.3), datum=1120.0,
            covered_height=ridge, features=(),
        )
        protected = shapely.box(-290, -12, 290, 12)
        one = WindSpruce.place(source, surfaces, np.array([0., -15.]), 2228, exclusion=protected)
        two = WindSpruce.place(source, surfaces, np.array([0., 15.]), 2228, exclusion=protected)
        self.assertIsNotNone(one)
        self.assertIsNotNone(two)
        self.assertTrue(one.crown_reservations.disjoint(protected))
        self.assertTrue(two.crown_reservations.disjoint(protected))

        def overlap(trees):
            return {
                tuple(root): (bearing, form, scale)
                for root, bearing, form, scale in zip(
                    trees.roots, trees.angles, trees.forms, trees.scale, strict=True,
                )
                if abs(root[1]) < 170
            }

        self.assertTrue(overlap(one))
        self.assertEqual(overlap(one), overlap(two))
        # Independent climates on opposite sides of the equator. Terrain,
        # occupied space and the deterministic sampling rule are unchanged.
        for lon, lat, datum in [(171., -42., 1050.), (9., 47., 1150.)]:
            other = SimpleNamespace(
                lon=lon, lat=lat, metres=metres_at(lat), datum=datum,
                covered_height=ridge, features=(),
            )
            trees = WindSpruce.place(other, surfaces, np.zeros(2), 2228, exclusion=protected)
            self.assertIsNotNone(trees)
            self.assertTrue(trees.crown_reservations.disjoint(protected))

        source.datum = 100.0
        self.assertIsNone(WindSpruce.place(source, surfaces, np.zeros(2), 2228, exclusion=protected))
        source.datum = 1120.0
        source.covered_height = lambda xy: np.zeros(len(xy))
        self.assertIsNone(WindSpruce.place(source, surfaces, np.zeros(2), 2228, exclusion=protected))
