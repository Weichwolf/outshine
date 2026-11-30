import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.craters_woodland import CRATERS_PLANTS, craters_sites
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plants.pinus.flexilis import FASCICLES, NEEDLES, limber_pine
from outshine.vegetation.plants.purshia.tridentata import (
    LEAVES,
    bitterbrush,
    bitterbrush_blade,
)


class CratersWoodlandTest(unittest.TestCase):
    def test_crown_can_overhang_a_block_without_rooting_on_it(self):
        def flat_quad(left, right):
            return (
                np.array([[left, -4, 0], [right, -4, 0], [right, 4, 0], [left, 4, 0]]),
                np.array([[0, 1, 2], [0, 2, 3]]),
            )

        left, left_faces = flat_quad(-6, 1.95)
        right, right_faces = flat_quad(2.01, 6)
        surfaces = {
            "ground": (np.vstack((left, right)), np.vstack((left_faces, right_faces + 4))),
            "sidewalk": flat_quad(-0.5, 0.5),
        }
        cover = SimpleNamespace(exclusion=shapely.box(2, -0.3, 3, 0.3))
        sites = np.array([[0, 0], [2.5, 0], [1.8, 0]])
        marks = np.zeros((len(sites), 3))
        roots, _, _, clearance = rooted_open_sites(
            cover, surfaces, np.zeros(2), 8, sites, marks, overhang=True
        )
        np.testing.assert_array_equal(roots, sites[[2]])
        np.testing.assert_allclose(clearance, [1.3])

    def test_mapped_woodland_needs_native_taxa_and_leaves_barren_cinders_open(self):
        pine, bitter = CRATERS_PLANTS
        xy = np.array([[0, 0], [1, 0], [2, 0], [3, 0]])
        marks = np.zeros((len(xy), 3))
        atlas = SimpleNamespace(
            observed_cells=lambda lat, lon: (np.array([3, 41, 2, 3]), None),
            observation_mask=lambda units, codes: np.isin(
                units, [int(code.rsplit(":", 1)[1]) for code in codes]
            ),
            native_mask=lambda lat, lon, taxon: (lon < 3) & np.isin(
                taxon, (pine.taxon, bitter.taxon)
            ),
        )
        cover = SimpleNamespace(
            atlas=atlas,
            source=SimpleNamespace(lon=0.0, lat=0.0, metres=np.ones(2)),
            land_cells=lambda *args, **kwargs: (np.full(len(xy), 60), None),
            coordinates=lambda points: points.T,
        )
        with patch("outshine.vegetation.craters_woodland.tile_sites", return_value=[(xy, marks)]):
            for plant in (pine, bitter):
                accepted, _ = craters_sites(cover, plant, np.zeros(2), 10, 2083)
                np.testing.assert_array_equal(accepted, xy[[0, 2]])

    def test_prototypes_keep_fine_leaf_and_needle_geometry(self):
        self.assertEqual(FASCICLES.group_size, 5)
        self.assertGreater(FASCICLES.spread, 0)
        far, far_radius = limber_pine(1, False)
        near, near_radius = limber_pine(1, True)
        self.assertAlmostEqual(far_radius, near_radius, delta=0.06)
        added = len(near[NEEDLES][0]) - len(far[NEEDLES][0])
        self.assertGreater(added, 0)
        self.assertEqual(added % (5 * FASCICLES.group_size), 0)
        shrub, _ = bitterbrush(1, True)
        self.assertGreater(len(shrub[LEAVES][1]), 1)
        blade = bitterbrush_blade(0.014, 0.007)["vertices"][:8]
        self.assertTrue(np.all(blade[[2, 4, 6], 1] > blade[[3, 5, 7], 1]))
