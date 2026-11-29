import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.eucalypt import (
    EUCALYPT_TAXA,
    LEAVES,
    PALE_BARK,
    ROOT_SINK_M,
    ROUGH_BARK,
    eucalypt_geometry,
    eucalypt_sites,
    grounded_eucalypt_stems,
)
from outshine.vegetation.open_cover import ARNHEM_LAND_TROPICAL_SAVANNA


class EucalyptTests(unittest.TestCase):
    def test_sites_respect_habitat_slope_water_paths_and_native_species(self):
        xy = np.column_stack(([-22, -11, 0, 12, 23, 34, 45], np.zeros(7)))
        marks = np.tile([0.31, 0.41, 0.09], (len(xy), 1))
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.where(lon == -22, 60, 10),
                np.where(lon == 45, 0, ARNHEM_LAND_TROPICAL_SAVANNA),
            ),
            native_mask=lambda lat, lon, taxon: (
                lon != 34 if taxon == EUCALYPT_TAXA[0] else lon != 23
            ),
        )
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.ones(2),
            covered_height=lambda probes: np.where(
                abs(probes[:, 0] - 12) <= 3, 0.85 * probes[:, 0], 0
            ),
        )
        features = (
            ("water", shapely.box(-2, -3, 2, 3), {}),
            (
                "transportation",
                shapely.LineString([(-11, -5), (-11, 5)]),
                {"class": "path"},
            ),
        )
        with patch(
            "outshine.vegetation.eucalypt.tile_sites", return_value=[(xy, marks)]
        ):
            positions, forms = eucalypt_sites(atlas, source, features, [], 100, 17)
        np.testing.assert_array_equal(positions, [[23, 0], [34, 0]])
        np.testing.assert_array_equal(forms[:, 0] < 2, [True, False])

    def test_woollybutt_changes_bark_while_stringybark_retains_it(self):
        woollybutt = eucalypt_geometry(1, False)
        stringybark = eucalypt_geometry(3, False)
        self.assertIn(PALE_BARK, woollybutt)
        self.assertNotIn(PALE_BARK, stringybark)
        for geometry, leaves in zip((woollybutt, stringybark), LEAVES, strict=True):
            stems, faces = geometry[ROUGH_BARK]
            foliage = geometry[leaves][0]
            self.assertGreater(np.ptp(foliage[:, 0]), 3.0)
            self.assertGreater(foliage[:, 2].max(), 11)
            self.assertGreater(len(faces), 100)
            self.assertGreater(len(stems), 100)
        stem, faces = woollybutt[ROUGH_BARK]
        self.assertLess(stem[faces, 2].mean(axis=1).max(), 0.45 * 12)
        stem, faces = stringybark[ROUGH_BARK]
        self.assertGreater(stem[faces, 2].mean(axis=1).max(), 10)

    def test_stem_collar_buries_in_sloped_solids(self):
        mesh = eucalypt_geometry(0, False)[ROUGH_BARK]
        anchor = np.array([[7.0, 6.0]])

        def height(xy):
            return 0.29 * xy[:, 0] + 0.10 * xy[:, 1]

        poses = np.column_stack((anchor, height(anchor) - ROOT_SINK_M, [0.51], [1.0]))
        grounded, _ = grounded_eucalypt_stems(mesh, poses, height)
        foot = grounded[np.abs(mesh[0][:, 2]) < 0.03]
        depth = height(foot[:, :2]) - foot[:, 2]
        self.assertGreater(len(foot), 4)
        self.assertGreater(depth.min(), 0.045)
        self.assertLess(depth.max(), 0.12)
