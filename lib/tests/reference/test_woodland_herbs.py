import unittest

import numpy as np
from outshine.geometry.geodesy import ecef
from outshine.vegetation.open_ground import small_shoot
from outshine.vegetation.plants.galium import odoratum
from outshine.vegetation.plants.oxalis import acetosella
from outshine.vegetation.plants.oxalis._leaflet import leaflet
from outshine.vegetation.understory import fern
from outshine.vegetation.woodland_herbs import woodland_herb_mixture


class WoodlandHerbTest(unittest.TestCase):
    def test_fern_preserves_coverage_and_extent_in_side_and_overhead_views(self):
        def projected_area(points, faces):
            a, b, c = points[faces].transpose(1, 0, 2)
            return np.abs(np.cross(b - a, c - a)).sum(axis=0) / 2.

        vertices, faces = fern()
        small = small_shoot("woodland ferns", vertices, faces)
        self.assertIsNone(small_shoot("woodland ferns", vertices, faces[:-1]))
        self.assertLess(len(small.faces), len(faces) / 3)
        np.testing.assert_allclose(
            projected_area(small.vertices, small.faces), projected_area(vertices, faces), rtol=.02,
        )
        for bound in (np.min, np.max):
            np.testing.assert_allclose(bound(small.vertices, axis=0), bound(vertices, axis=0), atol=.001)

    def test_distant_herbs_keep_each_blades_oriented_area(self):
        def area(points, indices, fan):
            a, b, c = points[indices].transpose(1, 0, 2)
            return np.cross(b - a, c - a).reshape(-1, fan, 3).sum(axis=1)

        for species in (odoratum, acetosella):
            for name, (points, faces) in species.geometry().items():
                with self.subTest(material=name):
                    small = small_shoot(name, points, faces)
                    self.assertIsNone(small_shoot(name, points, faces.copy()))
                    self.assertLessEqual(len(small.faces), len(faces) // 4)
                    self.assertEqual(small.faces.dtype, np.int32)
                    self.assertTrue(np.isfinite(small.vertices[small.faces]).all())
                    if name == species.LEAF:
                        detailed = area(points, faces, 8)
                        folded = area(small.vertices, small.faces, 2)
                        error = np.linalg.norm(detailed - folded, axis=1)
                        self.assertTrue(np.all(error < 3e-6 * np.linalg.norm(detailed, axis=1)))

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

    def test_temperate_herbs_follow_root_water_and_summer_warmth(self):
        earth = ecef(np.zeros(7), np.zeros(7), 0)
        warmth = np.array([5., 9., 16., 21., 27., 31., 16.])
        growth = np.array([1., 1., 1., .5, 1., 1., 0.])
        mix = woodland_herb_mixture(earth, warmth, growth, .35, 18)
        np.testing.assert_allclose(mix.sum(axis=1), 1)
        np.testing.assert_allclose(mix[:, 0], [1., .61, .22, .61, .61, 1., 1.])
        self.assertIsNone(woodland_herb_mixture(earth, warmth, growth * 0, .35, 18))

    def test_equal_habitats_share_named_cover_across_hemispheres(self):
        earth = ecef(np.array([52., -52., 20., -20.]), np.array([22., -123., 98., 160.]), 0)
        warmth, growth = np.full(4, 18.), np.ones(4)
        shaded = woodland_herb_mixture(earth, warmth, growth, .25, 18)
        uniform = woodland_herb_mixture(earth, 18., 1., .25, 18)
        np.testing.assert_array_equal(uniform, shaded)
        open_edge = woodland_herb_mixture(earth, warmth, growth, .65, 18)
        np.testing.assert_allclose(shaded[:, 1:].sum(axis=1), .78)
        np.testing.assert_allclose(open_edge[:, 0], shaded[:, 0])
        self.assertTrue(np.all(shaded[:, 2] >= open_edge[:, 2]))
        self.assertGreater(shaded[:, 2].mean(), open_edge[:, 2].mean())
