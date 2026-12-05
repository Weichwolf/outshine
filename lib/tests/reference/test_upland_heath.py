import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.vegetation.upland_heath import UPLAND_HEATH_RECIPES, UplandHeath


class UplandHeathTest(unittest.TestCase):
    def test_heath_instances_respect_rock_routes_and_leaf_season(self):
        source = SimpleNamespace(lon=0.001, lat=0.001, metres=np.array((111319.49, 111132.0)))
        clearing = shapely.box(-75, -75, 75, 75)
        route = shapely.LineString(((0, -75), (0, 75)))
        rock = shapely.box(1, 5, 25, 35)
        heath = UplandHeath.fit(
            source, clearing, 2228, 1.0, exclusion=shapely.Polygon(),
            features=(("transportation", route, {"class": "path"}),),
        )
        authority, *_ = heath.field(np.array(((0, 0), (3, 0), (74.5, 0))))
        self.assertEqual(authority[0], 0)
        self.assertGreater(authority[1], 0.95)
        self.assertLess(authority[2], 0.1)
        receipts = ({"kind": "vector", "tile": (14, 8192, 8191)},)

        def on_rock(xy):
            return shapely.intersects_xy(rock, *xy.T)

        summer = dict(heath.sites(np.zeros(2), receipts, on_rock))
        dormant = dict(replace(heath, leaf_area=0.0).sites(np.zeros(2), receipts, on_rock))
        self.assertEqual(set(summer), {(plant, True) for plant in UPLAND_HEATH_RECIPES})
        for (species, _), sites in summer.items():
            self.assertFalse(on_rock(sites.xy).any())
            self.assertGreater(np.min(abs(sites.xy[:, 0])), 0.63)
            np.testing.assert_array_equal(sites.xy, dormant[species, False].xy)
            plant = UPLAND_HEATH_RECIPES[species]
            self.assertIn(plant.FOLIAGE, plant.geometry(0, 0, True))
            self.assertEqual(set(plant.geometry(0, 0, False)), {plant.BARK})

    def test_unresolved_heath_inherits_its_season_across_the_support(self):
        source = SimpleNamespace(lon=0.001, lat=0.001, metres=np.array((111319.49, 111132.0)))
        footprint = shapely.box(130, -23, 250, 23)
        heath = UplandHeath.fit(
            source, footprint, 2228, 1.0, features=(), exclusion=shapely.Polygon(),
        )
        summer = heath.landscape(np.zeros(2)).pixels
        dormant = replace(heath, leaf_area=0.0).landscape(np.zeros(2)).pixels
        np.testing.assert_array_equal(summer[..., 3], dormant[..., 3])
        full = summer[..., 3] == 255
        self.assertTrue(full.any())
        self.assertGreater(summer[full, 1].mean(), dormant[full, 1].mean())
        self.assertLess(summer[full, 0].mean(), dormant[full, 0].mean())
