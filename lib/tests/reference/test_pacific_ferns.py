import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation import hawaiian_cliffs
from outshine.vegetation.fern_cover import (
    add_fern_crown,
    fern_geometry_share,
    near_fern_batches,
)
from outshine.vegetation.pacific_ferns import fern_mask
from outshine.vegetation.plants.dicksonia import antarctica
from outshine.vegetation.plants.dicranopteris import linearis
from outshine.vegetation.plants.polystichum import munitum
from outshine.vegetation.riparian_ferns import SOFT_TREE_FERN
from outshine.vegetation.species_catalog import load_species_catalog


class PacificFernTest(unittest.TestCase):
    def test_tree_fern_material_retains_the_unresolved_crown_area(self):
        live = np.array([0.04, 0.11, 0.03])
        grid = np.arange(-3, 3.01, 0.25)
        centre = np.zeros(2)
        full = np.zeros((len(grid), len(grid), 5))
        add_fern_crown(full, grid, grid, centre, 2.4, 0.42, 1, live, 0.6)
        for distance in (45, 52, 63, 71, 78, 95):
            geometry = fern_geometry_share(distance, SOFT_TREE_FERN.reach)
            material = np.zeros_like(full)
            add_fern_crown(material, grid, grid, centre, 2.4, 0.42, 1-geometry, live, 0.6)
            visible = 1 - (1 - material[..., 3]) * np.power(1 - full[..., 3], geometry)
            np.testing.assert_allclose(visible, full[..., 3], atol=1e-8)
            np.testing.assert_allclose(material[..., :3], material[..., 3:4] * live)

        positions = np.array([[45, 0, 1, 0.2, 1.1], [63, 0, 2, 0.4, 1.2], [78, 0, 3, 0.6, 1.3]])
        stands = ((SOFT_TREE_FERN, antarctica.PINNULES, (("test", 0, {}, positions),)),)
        (_, _, _, visible), = near_fern_batches(stands, centre)
        np.testing.assert_array_equal(visible[:, :4], positions[:2, :4])
        self.assertEqual(visible[0, 4], positions[0, 4])
        self.assertLess(visible[1, 4], positions[1, 4])

    def test_soft_tree_fern_detail_preserves_the_stipe_attachments(self):
        species = load_species_catalog()
        self.assertIn(antarctica.TAXON_ID, species.candidate_ids(("VIC",)))
        self.assertNotIn(antarctica.TAXON_ID, species.candidate_ids(("GRB",)))
        for variant in range(4):
            with self.subTest(variant=variant):
                coarse, low_radius = antarctica.soft_tree_fern(variant, False)
                fine, high_radius = antarctica.soft_tree_fern(variant, True)
                self.assertEqual(set(fine), set(antarctica.MATERIALS))
                low_rachis = coarse[antarctica.RACHIS][0]
                high_rachis = fine[antarctica.RACHIS][0]
                # The first complete ring fixes each frond's position and orientation.
                np.testing.assert_array_equal(
                    low_rachis.reshape(-1, 9 * 5 + 2, 3)[:, :5],
                    high_rachis.reshape(-1, 14 * 5 + 2, 3)[:, :5],
                )
                self.assertAlmostEqual(low_radius, high_radius, delta=0.06)
                self.assertGreater(len(fine[antarctica.PINNULES][1]),
                                   5 * len(coarse[antarctica.PINNULES][1]))

    def test_uluhe_placement_requires_a_mapped_cliff_and_native_range(self):
        plant = hawaiian_cliffs.ULUHE
        atlas = SimpleNamespace(
            species=load_species_catalog(),
            observation_indices={hawaiian_cliffs.NATIVE_WET_CLIFF: (1,)},
            contains_observations=lambda bounds, units: True,
            land_cells=lambda lat, lon: (
                np.where(lon == 8, 10, 30), np.full(len(lat), 623),
            ),
        )

        def native_mask(lat, lon, taxon, *, regional_fallback):
            self.assertEqual(taxon, linearis.TAXON_ID)
            self.assertEqual(regional_fallback, {623: "HAW"})
            return lon != 12

        atlas.native_mask = native_mask
        source = SimpleNamespace(datum=1200, covered_height=lambda xy: np.zeros(len(xy)))
        cover = SimpleNamespace(atlas=atlas, source=source, coordinates=lambda xy: xy.T)
        points = np.array([[3.0, 4.0], [8.0, 4.0], [12.0, 4.0], [6.0, 4.0], [20.0, 4.0]])
        marks = np.zeros((len(points), 3))
        with (
            patch.object(hawaiian_cliffs, "tile_sites", return_value=((points, marks),)),
            patch.object(hawaiian_cliffs, "cliff_shrubland", return_value=shapely.box(1, 2, 4, 6)),
            patch.object(hawaiian_cliffs, "patch_density", return_value=np.ones(4)),
            patch.object(hawaiian_cliffs, "rooted_woody_batches", return_value=()) as rooted,
        ):
            list(hawaiian_cliffs.cliff_plant_batches(
                plant, cover, {}, np.zeros(2), 2083, (10, 20, 30, 60)
            ))
        self.assertEqual(rooted.call_args.args[1], plant)
        np.testing.assert_array_equal(rooted.call_args.args[5], points[[0, 3]])

    def test_uluhe_detail_resamples_pinnules_without_moving_the_fronds(self):
        for variant in range(4):
            with self.subTest(variant=variant):
                coarse, coarse_radius = linearis.uluhe(variant, False)
                fine, fine_radius = linearis.uluhe(variant, True)
                c, low_faces = coarse[linearis.LEAF]
                f, high_faces = fine[linearis.LEAF]
                self.assertTrue(np.isfinite(c).all() and np.isfinite(f).all())
                self.assertGreater(fine_radius, 0.7)
                self.assertLess(fine_radius, 1.25)
                self.assertAlmostEqual(coarse_radius, fine_radius, delta=0.006)
                self.assertAlmostEqual(np.max(c, axis=0)[2], np.max(f, axis=0)[2], delta=0.006)
                self.assertGreater(len(high_faces), 2 * len(low_faces))

    def test_woodland_and_native_range_gate_the_regional_recipe(self):
        xy = np.zeros((4, 2))
        cover = SimpleNamespace(
            atlas=SimpleNamespace(
                species=load_species_catalog(),
                native_mask=lambda lat, lon, taxon: np.array([True, False, True, True]),
            ),
            coordinates=lambda cells: cells.T,
            land_cells=lambda cells, include_wood: (
                np.array([10, 10, 60, 10]),
                np.array([351, 351, 359, 377]),
            ),
        )
        np.testing.assert_array_equal(
            fern_mask(cover, xy, redwood=None), [True, False, False, False]
        )
        # Archives inferred sword fern from the surveyed redwood community.
        cover.atlas.species = SimpleNamespace(records={})
        np.testing.assert_array_equal(
            fern_mask(
                cover, xy, redwood=lambda cells: np.array([True, False, False, False])
            ),
            [True, False, False, False],
        )

    def test_needle_toothed_pinna_retains_its_basal_auricle(self):
        vertices, _ = munitum.pinna(True)
        rows = vertices.reshape(-1, 3, 3)
        self.assertGreater(rows[2, 2, 0], -1.8 * rows[2, 0, 0])
        self.assertLess(rows[-2, 2, 0], rows[2, 2, 0] * 0.3)

    def test_detail_levels_keep_the_rosette_envelope(self):
        for variant in range(4):
            with self.subTest(variant=variant):
                coarse, low_radius = munitum.geometry(variant, False)
                fine, high_radius = munitum.geometry(variant, True)
                c, low_faces = coarse[munitum.FROND]
                f, high_faces = fine[munitum.FROND]
                self.assertTrue(np.isfinite(c).all() and np.isfinite(f).all())
                self.assertLess(high_radius, 1.3)
                self.assertAlmostEqual(low_radius, high_radius, delta=0.035)
                self.assertAlmostEqual(c[:, 2].max(), f[:, 2].max(), delta=0.035)
                self.assertGreater(f[:, 2].max(), 0.5)
                self.assertGreater(len(high_faces), 15 * len(low_faces))
