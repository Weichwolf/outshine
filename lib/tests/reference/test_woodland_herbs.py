import unittest

import numpy as np
from outshine.geometry.geodesy import ecef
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

    def test_light_mesh_keeps_each_shoot_and_projected_leaf_area(self):
        import shapely
        from outshine.vegetation.woodland_herbs import probe_herb_faces

        for species in (odoratum, acetosella):
            for name, (vertices, faces) in species.geometry().items():
                with self.subTest(material=name):
                    reduced = probe_herb_faces(name, vertices, faces)
                    self.assertLess(len(reduced), len(faces))
                    self.assertEqual(reduced.dtype, np.int32)
                    # A different mesh can share the material.
                    copied = faces.copy()
                    self.assertIs(probe_herb_faces(name, vertices, copied), copied)

                    def footprint(indices, vertices=vertices):
                        return shapely.union_all(shapely.polygons(vertices[indices, :2]))

                    original, light = footprint(faces), footprint(reduced)
                    self.assertLess(light.symmetric_difference(original).area, .02 * original.area)
                    if name == species.LEAF:
                        # Each blade remains attached to its own whorl or petiole.
                        root = 0 if species is odoratum else 1
                        np.testing.assert_array_equal(
                            np.unique(reduced[:, 0]), np.arange(root, len(vertices), 9),
                        )
                    else:
                        # Closed tubes have a reverse edge for every directed edge.
                        edges = np.concatenate([reduced[:, [i, (i + 1) % 3]] for i in range(3)])
                        self.assertCountEqual(map(tuple, edges), map(tuple, edges[:, ::-1]))

    def test_regional_recipe_fades_into_generic_cover_and_favours_sorrel_in_shade(self):
        latitude = np.full(4, 52.0)
        longitude = np.array([22.0, 37.0, 41.8, 42.2])
        earth = ecef(latitude, longitude, 0)
        shaded = woodland_herb_mixture(earth, latitude, longitude, np.full(4, .25), 18)
        open_edge = woodland_herb_mixture(earth, latitude, longitude, np.full(4, .65), 18)
        np.testing.assert_allclose(shaded.sum(axis=1), 1)
        self.assertTrue(np.all(np.diff(shaded[:, 0]) > 0))
        self.assertGreater(shaded[0, 2], open_edge[0, 2])
        np.testing.assert_array_equal(shaded[-1], [1.0, 0.0, 0.0])
        longitude = np.full(4, -123.0)
        self.assertIsNone(woodland_herb_mixture(ecef(latitude, longitude, 0), latitude, longitude, .4, 18))
