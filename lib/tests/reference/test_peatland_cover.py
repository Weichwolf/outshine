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
        peatland = Peatland(cover, shapely.box(-2, -3, 0, 3))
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
