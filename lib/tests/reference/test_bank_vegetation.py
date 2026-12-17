import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.bank_vegetation import bank_plants, reed, sedge
from outshine.water.shore_grade import shore_grade
from outshine.water.water_surface import WaterBody


class BankVegetationTest(unittest.TestCase):
    def setUp(self):
        self.body = WaterBody(shapely.box(-8, -5, 0, 5), 0, water_class="pond")
        self.extent = shapely.box(-8, -5, 8, 5)
        self.path = shapely.box(2, -1, 4, 1)
        self.source = SimpleNamespace(
            lon=0,
            lat=0,
            metres=np.array([111319, 111132]),
            datum=0,
            features=[],
            receipts=[
                {"kind": "vector", "tile": (14, x, y)}
                for x in (8191, 8192)
                for y in (8191, 8192)
            ],
        )
        xy = np.array([[0, -5], [8, -5], [8, 5], [0, 5]])
        ground = np.column_stack((xy, 0.2 * xy[:, 0]))
        self.soil = {"grass": (ground, [(0, 1, 2), (0, 2, 3)])}

    def plants(self, grass=0.88, eye=(2, 0, 1.7), **options):
        shore = shore_grade((self.body,), self.extent, self.path)
        return {
            name: vertices
            for name, vertices, _ in bank_plants(
                self.soil, self.source, shore, np.array(eye), 18, grass=grass, **options
            )
        }

    def test_solved_bank_sites_ignore_cover_tags_and_stay_fixed_across_views(self):
        plants = self.plants()
        self.assertIn("bank sedge", plants)
        self.source.features = [("landcover", self.extent, {"class": "sand"})]
        shifted = self.plants(eye=(4, 1, 2))
        self.assertEqual(plants.keys(), shifted.keys())
        for name, vertices in plants.items():
            np.testing.assert_array_equal(vertices, shifted[name])
        self.assertLess(
            len(self.plants(grass=0.14).get("bank sedge", [])),
            len(plants["bank sedge"]),
        )
        self.assertFalse(self.plants(exclusion=self.extent))
        self.soil["sidewalk"] = self.soil["grass"]
        self.assertFalse(self.plants())
        self.soil.clear()
        self.assertFalse(self.plants())

    def test_skip_marine_temporary_and_controlled_water(self):
        pond = self.body
        for options in (
            {"water_class": "ocean"},
            {"intermittent": True},
            {"control": object()},
        ):
            with self.subTest(**options):
                self.body = replace(pond, **options)
                self.assertFalse(self.plants())

    def test_wet_bank_plants_follow_the_slope_and_leave_the_path_and_water_clear(self):
        candidates = np.array(
            [
                [-1, -2],
                [1.5, -2],
                [2.5, 0],
                [1, 2.5],
                [5.2, 2.5],
                [0.05, -2.5],
                [2, 3.5],
            ]
        )
        marks = np.tile([0.22, 0.35, 0.0], (len(candidates), 1))
        module = "outshine.vegetation.bank_vegetation"
        with (
            patch(module + ".tile_sites", return_value=[(candidates, marks)]),
            patch(
                module + ".patch_density",
                side_effect=lambda source, xy, seed: (xy[:, 1] < 0).astype(float),
            ),
        ):
            plants = self.plants(exclusion=shapely.box(1.6, 3, 5, 5))
            self.body = replace(self.body, water_class="river")
            self.assertEqual(set(self.plants()), {"bank sedge"})
        self.assertEqual(len(plants["reed culms"]), len(reed()["reed culms"][0]))
        self.assertEqual(len(plants["bank sedge"]), len(sedge()["bank sedge"][0]))
        self.assertAlmostEqual(plants["reed culms"][:, 2].min(), 0.286)
        for vertices in plants.values():
            self.assertTrue((vertices[:, 0] > 0).all())
            self.assertFalse(shapely.intersects_xy(self.path, *vertices[:, :2].T).any())
