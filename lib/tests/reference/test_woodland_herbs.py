import unittest
from types import SimpleNamespace

import numpy as np
from outshine.vegetation.plants.galium import odoratum
from outshine.vegetation.plants.oxalis import acetosella
from outshine.vegetation.plants.oxalis._leaflet import leaflet
from outshine.vegetation.woodland_herbs import woodland_herb_mixture


class WoodlandHerbTest(unittest.TestCase):
    def test_named_herbs_keep_whorls_and_basal_leaflets(self):
        leaves = odoratum.geometry()[odoratum.LEAF][0].reshape(-1, len(odoratum.LEAF_POINTS), 3)
        origins, whorls = np.unique(leaves[:, 0], axis=0, return_counts=True)
        self.assertEqual(len(origins), 24)
        self.assertTrue(((whorls >= 6) & (whorls <= 8)).all())
        self.assertGreaterEqual(origins[:, 2].max(), 0.17)
        blades = acetosella.geometry()[acetosella.LEAF][0].reshape(-1, len(leaflet(False)[0]), 3)
        hubs, leaflets = np.unique(blades[:, 1], axis=0, return_counts=True)
        self.assertEqual(len(hubs), 35)
        self.assertTrue((leaflets == 3).all())
        self.assertLessEqual(hubs[:, 2].max(), 0.107)

    def test_regional_recipe_fades_into_generic_cover_and_favours_sorrel_in_shade(self):
        source = SimpleNamespace(lon=22.0, lat=52.0, metres=np.array([68_000., 111_132.]))
        latitude = np.full(4, 52.0)
        longitude = np.array([22.0, 37.0, 41.8, 42.2])
        xy = (np.column_stack((longitude, latitude)) - [source.lon, source.lat]) * source.metres
        shaded = woodland_herb_mixture(source, xy, latitude, longitude, np.full(4, .25), 18)
        open_edge = woodland_herb_mixture(source, xy, latitude, longitude, np.full(4, .65), 18)
        np.testing.assert_allclose(shaded.sum(axis=1), 1)
        self.assertTrue(np.all(np.diff(shaded[:, 0]) > 0))
        self.assertGreater(shaded[0, 2], open_edge[0, 2])
        np.testing.assert_array_equal(shaded[-1], [1.0, 0.0, 0.0])
        self.assertIsNone(woodland_herb_mixture(
            source, xy, latitude, np.full(4, -123.0), np.full(4, 0.4), 18,
        ))
