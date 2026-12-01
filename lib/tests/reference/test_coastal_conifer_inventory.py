import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.vegetation.atlas import VegetationAtlas
from outshine.vegetation.coastal_conifer import vertical_height
from outshine.vegetation.forest_inventory import COASTAL_CONIFERS, ForestInventory
from outshine.vegetation.regional_canopy import crown_template
from outshine.vegetation.species_catalog import load_species_catalog

from lib.tests.fixtures.vegetation.build_atlas import bc_forest_stands, covering_keys


class CoastalConiferInventoryTest(unittest.TestCase):
    def test_lynn_inventory_resolves_basal_shares_and_shared_canopy_scale(self):
        source = SimpleNamespace(
            lon=-123.0182182707, lat=49.3444379802, metres=np.array([72_000, 111_000])
        )
        keys = covering_keys(((source.lat, source.lon),))
        with tempfile.TemporaryDirectory() as folder:
            atlas = VegetationAtlas.__new__(VegetationAtlas)
            atlas.root = Path(folder)
            atlas.manifest = {"forest_stands": bc_forest_stands(atlas.root, keys)}
            rows = tuple(atlas.forest_stands(shapely.Point(source.lon, source.lat)))
            self.assertEqual(len(rows), 1)
            record, _ = rows[0]
            self.assertEqual(record["profile"], "bc-vri-59105572")
            self.assertEqual(record["species"], [["FDC", 80], ["HW", 15], ["CW", 5]])
            inventory = ForestInventory.from_atlas(atlas, source, 250)

        xy = np.zeros((1000, 2))
        marks = np.full((len(xy), 3), 1.425)
        marks[:, 0] = (np.arange(len(xy)) + 0.5) / len(xy)
        species, scale = inventory.classify(xy, marks, True)
        local = inventory.classify(xy, marks, np.ones(len(xy), dtype=bool))
        np.testing.assert_array_equal(local[0], species)
        np.testing.assert_array_equal(local[1], scale)
        self.assertEqual(set(species), set(COASTAL_CONIFERS))
        self.assertGreater(np.mean(species == "coastal Douglas-fir"), 0.60)
        self.assertLess(np.mean(species == "coastal Douglas-fir"), 0.80)
        catalog = load_species_catalog()
        for name, recipe in COASTAL_CONIFERS.items():
            with self.subTest(species=name):
                self.assertIn(recipe.TAXON_ID, catalog.candidate_ids(("BRC",)))
                height = (
                    record["leading_height_m"]
                    if name == "coastal Douglas-fir"
                    else record["second_height_m"]
                )
                np.testing.assert_allclose(
                    scale[species == name] * vertical_height(recipe.plan(1)), height
                )
                crown, stem = crown_template(name, 1)
                self.assertGreater(np.min(crown[0][:, 2]), 0.20 * height)
                self.assertAlmostEqual(
                    np.max(stem[0][:, 2]), vertical_height(recipe.plan(1)), delta=0.04
                )
        _, juvenile = inventory.classify(xy, marks, False)
        np.testing.assert_array_equal(juvenile, marks[:, 2])
        distant, unchanged = inventory.classify(np.full_like(xy, 20_000), marks, True)
        self.assertFalse(np.any(distant != ""))
        np.testing.assert_array_equal(unchanged, marks[:, 2])
