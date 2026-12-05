"""Wind-shaped stems retain their solved placement and lee direction across detail."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.vegetation.atlas import RecordedTree, grid_cell
from outshine.vegetation.plants.picea import rubens
from outshine.vegetation.recorded_trees import recorded_tree_batches

from lib.tests.fixtures.vegetation.build_atlas import bear_rocks_spruce_crowns
from lib.tests.fixtures.vegetation.catalog import load_sites


class FlagSpruceTests(unittest.TestCase):
    def test_upper_windward_limbs_are_stunted(self):
        for variant in range(rubens.VARIANTS):
            plan = rubens.wind_exposed_plan(variant).wood
            limbs = [plan.axis(path) for path in plan.children(())]
            scales = np.asarray(plan.levels[1].length_scales)
            upper = np.array([limb.parent_parameter >= 0.32 for limb in limbs])
            projection = np.array([limb.frame[0, 1] for limb in limbs])
            self.assertLess(scales[upper & (projection < -0.4)].max(), 0.13)
            self.assertGreater(scales[upper & (projection > 0.75)].mean(), 0.70)

    def test_atlas_crowns_reuse_heading_when_detail_changes(self):
        site = load_sites()["us-bear-rocks-dolly-sods-heath"]
        key = grid_cell(site["latitude"], site["longitude"])[0]
        tiles, _, _ = bear_rocks_spruce_crowns((key,))
        [rows] = tiles.values()
        tree = RecordedTree(**rows[0])
        cover = SimpleNamespace(
            atlas=SimpleNamespace(
                recorded_trees=lambda bounds: (tree,),
                species=SimpleNamespace(records={rubens.TAXON_ID}),
            ),
            source=SimpleNamespace(metric=lambda x, y: np.zeros((len(x), 2))),
            coordinates=lambda xy: np.zeros((2, len(xy))),
        )
        roots = (np.zeros((1, 2)), np.array([0]), np.array([6.0]), np.array([10.0]))
        with patch("outshine.vegetation.recorded_trees.rooted_open_sites", return_value=roots):
            [near] = recorded_tree_batches(cover, None, np.array([8.0, 0.0]))
            [far] = recorded_tree_batches(cover, None, np.array([80.0, 0.0]))
        self.assertEqual(near[:2], far[:2])
        expected = [[0, 0, 6, np.radians(90 - tree.lee_heading_deg), 1]]
        np.testing.assert_array_equal(near[3], expected)
        np.testing.assert_array_equal(far[3], expected)
        self.assertGreater(len(near[2][rubens.FOLIAGE][1]), len(far[2][rubens.FOLIAGE][1]))

    def test_route_reservation_uses_one_crown_envelope(self):
        for distance in (8, 40, 80):
            self.assertIsNone(rubens.recorded_geometry(0, distance, 4, 2, 0, 0.5))
