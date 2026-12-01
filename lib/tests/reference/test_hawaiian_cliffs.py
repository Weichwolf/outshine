import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation import hawaiian_cliffs
from outshine.vegetation.plants.metrosideros import polymorpha
from outshine.vegetation.species_catalog import load_species_catalog


class HawaiianCliffsTest(unittest.TestCase):
    def test_ohia_requires_native_wet_shrubland_or_a_vegetated_margin(self):
        plant = hawaiian_cliffs.OHIA
        atlas = SimpleNamespace(
            species=load_species_catalog(),
            observation_indices={hawaiian_cliffs.NATIVE_WET_CLIFF: (1,)},
            contains_observations=lambda bounds, units: True,
            land_cells=lambda lat, lon: (np.array([10, 60, 30, 10, 30]), np.full(5, 623)),
        )

        def native_mask(lat, lon, taxon, *, regional_fallback):
            self.assertEqual(taxon, polymorpha.TAXON_ID)
            self.assertEqual(regional_fallback, {623: "HAW"})
            return lon != 7

        atlas.native_mask = native_mask
        source = SimpleNamespace(datum=1200, covered_height=lambda xy: np.zeros(len(xy)))
        cover = SimpleNamespace(atlas=atlas, source=source, coordinates=lambda xy: xy.T)
        points = np.array([[2.0, 4.0], [3.0, 4.0], [5.0, 4.0], [6.0, 4.0], [7.0, 4.0]])
        marks = np.zeros((len(points), 3))
        with (
            patch.object(hawaiian_cliffs, "tile_sites", return_value=((points, marks),)),
            patch.object(hawaiian_cliffs, "cliff_shrubland", return_value=shapely.box(1, 2, 4, 6)),
            patch.object(hawaiian_cliffs, "patch_density", return_value=np.ones(5)),
            patch.object(hawaiian_cliffs, "rooted_woody_batches", return_value=()) as rooted,
        ):
            list(hawaiian_cliffs.cliff_plant_batches(
                plant, cover, {}, np.zeros(2), 2083, (10, 20, 30)
            ))
        np.testing.assert_array_equal(rooted.call_args.args[5], points[[0, 2]])

    def test_ohia_opposite_leaf_crowns_keep_their_scaffold_across_lod(self):
        for form in range(4):
            with self.subTest(form=form):
                plan = polymorpha.ridge_plan(form)
                self.assertEqual(plan.levels[-1].arrangement, "decussate")
                coarse, coarse_radius = polymorpha.ridge_shrub(form, False)
                fine, fine_radius = polymorpha.ridge_shrub(form, True)
                coarse_wood, _ = coarse[polymorpha.BARK]
                fine_wood, _ = fine[polymorpha.BARK]
                np.testing.assert_array_equal(coarse_wood, fine_wood[:len(coarse_wood)])
                self.assertAlmostEqual(coarse_radius, fine_radius, delta=0.14)
                self.assertGreater(fine[polymorpha.FOLIAGE][0][:, 2].max(), 1.1)
                self.assertGreater(len(fine[polymorpha.FOLIAGE][1]), 4 * len(coarse[polymorpha.FOLIAGE][1]))
