import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.volcanic import SLAB_LAVA_FORM
from outshine.vegetation.atlas import VegetationAtlas
from outshine.vegetation.coastal_conifer import vertical_height
from outshine.vegetation.forest_inventory import (
    COASTAL_CONIFERS,
    FUJI_LAVA_UNIT,
    ForestInventory,
)
from outshine.vegetation.plants.chamaecyparis import obtusa
from outshine.vegetation.plants.picea import abies
from outshine.vegetation.plants.pinus import sylvestris
from outshine.vegetation.plants.tsuga import sieboldii
from outshine.vegetation.regional_canopy import crown_template
from outshine.vegetation.species_catalog import load_species_catalog

from lib.tests.fixtures.vegetation.build_atlas import bc_forest_stands, covering_keys


class CoastalConiferInventoryTest(unittest.TestCase):
    def test_dominant_tree_groups_keep_shared_stature_and_skip_unresolved_forms(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.array([100_000, 100_000]))
        records = tuple(
            ({"dlr_tree_species": code}, shapely.box(x, -0.00025, x + 0.0005, 0.00025))
            for code, x in enumerate((0.0, 0.0005, 0.001))
        )
        atlas = SimpleNamespace(
            forest_stands=lambda extent: records,
            geology_indices={}, species=load_species_catalog(),
        )
        inventory = ForestInventory.from_atlas(atlas, source, 250)
        marks = np.array([[0.2, 0.4, 1.62], [0.8, 0.2, 1.34], [0.6, 0.7, 1.24]])
        xy = np.array([[25.0, 0.0], [75.0, 0.0], [125.0, 0.0]])
        for mature in (True, False):
            species, scale = inventory.classify(xy, marks, mature)
            np.testing.assert_array_equal(species, [sylvestris.SPECIES, abies.SPECIES, ""])
            np.testing.assert_array_equal(scale, marks[:, 2])
        self.assertEqual(inventory.observed_woodland, ())

    def test_lynn_inventory_resolves_basal_shares_and_shared_canopy_scale(self):
        source = SimpleNamespace(
            lon=-123.0182182707, lat=49.3444379802, metres=np.array([72_000, 111_000])
        )
        keys = covering_keys(((source.lat, source.lon),))
        with tempfile.TemporaryDirectory() as folder:
            atlas = VegetationAtlas.__new__(VegetationAtlas)
            atlas.root = Path(folder)
            atlas.manifest = {"forest_stands": bc_forest_stands(atlas.root, keys)}
            atlas.geology_indices = {}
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

    def test_fuji_conifers_replace_only_woodland_anchors_on_the_mapped_flow(self):
        source = SimpleNamespace(lon=138.65, lat=35.48, metres=np.array([90_600, 111_000]))
        atlas = SimpleNamespace(
            forest_stands=lambda extent: (),
            geology_indices={FUJI_LAVA_UNIT: 1, "other slab lava": 2},
            geology_forms={SLAB_LAVA_FORM: (1, 2)},
            geology_cells=lambda lat, lon: np.where(lon < source.lon, 1, 2),
            species=load_species_catalog(),
        )
        inventory = ForestInventory.from_atlas(atlas, source, 250)
        xy = np.array([[-100.0, 0.0]] * 3 + [[100.0, 0.0]])
        marks = np.array([[0.1, 0.0, 0.92], [0.8, 0.0, 1.04], [0.95, 0.0, 1.1], [0.1, 0.0, 1.0]])
        expected = [obtusa.SPECIES, sieboldii.SPECIES, "", ""]
        for canopy in (np.ones(len(xy), dtype=bool), np.array([True, False, True, False])):
            names, scale = inventory.classify(xy, marks, canopy)
            np.testing.assert_array_equal(names, expected)
            for index, recipe in enumerate((obtusa, sieboldii)):
                if canopy[index]:
                    height = scale[index] * vertical_height(recipe.plan(1))
                    self.assertGreaterEqual(height, recipe.CANOPY_RANGE_M[0] - 1e-8)
                    self.assertLessEqual(height, recipe.CANOPY_RANGE_M[1] + 1e-8)
                else:
                    self.assertEqual(scale[index], marks[index, 2])
            np.testing.assert_array_equal(scale[2:], marks[2:, 2])
        self.assertTrue(inventory.conifer_floor.is_empty)
        atlas.species = load_species_catalog(
            "7add5c9b1cc9f4c45e57a85988e6d96bf4cc5f0605a2ce8643c62f6decfbdd94"
        )
        self.assertIsNone(ForestInventory.from_atlas(atlas, source, 250))
