import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.forest_sorrel import ForestSorrel
from outshine.vegetation.plants.oxalis import oregana


class ForestSorrelTest(unittest.TestCase):
    def test_shelter_strengthens_patches_within_native_woods(self):
        domain = shapely.box(-50, -50, 50, 50)
        cover = SimpleNamespace(
            source=object(),
            coordinates=lambda xy: xy.T,
            atlas=SimpleNamespace(native_mask=lambda lat, lon, taxon: lon >= 0),
        )
        stems = np.array([[0, 0], [3, 0], [0, 3]])
        positions = np.array([[0, 0], [28, 0], [-3, 0], [51, 0]])

        def evidence(xy):
            return np.ones(len(xy), dtype=bool)

        summer = ForestSorrel(cover, domain, evidence, stems, 2083, 0.0)
        snow = ForestSorrel(cover, domain, evidence, stems, 2083, 0.16)
        with patch(
            "outshine.vegetation.forest_sorrel.patch_density",
            side_effect=lambda source, xy, *args, **kwargs: np.full(len(xy), 0.66),
        ):
            weight = summer.fraction(positions)
            self.assertGreater(weight[0], weight[1])
            self.assertGreater(weight[1], 0)
            np.testing.assert_array_equal(weight[2:], 0)
            np.testing.assert_array_equal(snow.fraction(positions), 0)

    def test_rosettes_keep_three_notched_leaflets_on_each_petiolate_leaf(self):
        for detail in (False, True):
            template, _ = oregana.leaflet(detail)
            self.assertEqual(template[:, 1].max(), 1.0)
            self.assertLess(template[template[:, 0] == 0, 1].max(), 0.8)
            for form in range(4):
                meshes, radius = oregana.geometry(form, detail)
                leaf = oregana.LEAF if form % 2 == 0 else oregana.SHADE_LEAF
                positions, _ = meshes[leaf]
                self.assertEqual(len(positions), 3 * (4 + form) * len(template))
                self.assertLess(radius, 0.16)
                self.assertTrue(np.isfinite(positions).all())
