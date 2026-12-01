import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.peatland import Peatland
from outshine.vegetation.plants.chamaedaphne import calyculata


class PeatlandCoverTest(unittest.TestCase):
    def test_wet_margin_favours_sedges_and_keeps_shrub_range(self):
        native = np.array([True, True, False])
        cover = SimpleNamespace(
            month=10,
            source=object(),
            coordinates=lambda xy: xy.T,
            atlas=SimpleNamespace(native_mask=lambda *_: native),
        )
        water = shapely.box(-2, -3, 0, 3)
        peatland = Peatland(cover, water, water)
        xy = np.array([[0.15, 0.0], [4.0, 0.0], [4.0, 1.0]])
        field = np.full(len(xy), 0.55)
        with (
            patch.object(Peatland, "hummocks", return_value=field),
            patch("outshine.vegetation.peatland.patch_density", return_value=field),
        ):
            shrub, bronze, sedge, straw = peatland.low_cover(
                xy, 2083, peatland.shore_distance(xy)
            )
        self.assertLess(shrub[0], shrub[1])
        self.assertEqual(shrub[2], 0)
        self.assertEqual(bronze[0], bronze[1])
        self.assertGreater(sedge[0], sedge[1])
        self.assertLess(straw[0], straw[1])

    def test_fringe_infers_wetland_only_toward_unbroken_land(self):
        cover = SimpleNamespace(
            source=SimpleNamespace(metres=np.array([78_000, 111_300]))
        )
        water = shapely.box(-2, -30, 0, 30)
        channel = shapely.box(2, 5, 3, 20)
        peatland = Peatland(cover, water.union(channel), water)
        xy = np.array([[0.4, 0.0], [0.4, 10.0], [1.6, 0.0], [-0.4, 0.0], [4.0, 0.0]])
        with patch.object(
            Peatland, "contains", side_effect=lambda points: points[:, 0] > 3.5
        ):
            confidence = peatland.fringe_evidence(
                xy, peatland.shore_distance(xy, fitted=True), np.zeros(5, dtype=bool)
            )
        self.assertGreater(confidence[0], confidence[2])
        self.assertGreater(confidence[2], 0.0)
        np.testing.assert_array_equal(confidence[[1, 3, 4]], 0)

    def test_grouped_foliage_preserves_low_shrub_envelope(self):
        for form in (0, 1):
            with self.subTest(form=form):
                full, radius = calyculata.geometry(form, 0)
                leaves, faces = full[calyculata.FOLIAGE]
                far, far_radius = calyculata.geometry(form, 96)
                far_leaves, far_faces = far[calyculata.FOLIAGE]
                self.assertLess(len(far_faces), len(faces) / 50)
                self.assertAlmostEqual(far_radius, radius, delta=0.04)
                self.assertGreater(far_leaves[:, 2].max(), 0.82 * leaves[:, 2].max())
