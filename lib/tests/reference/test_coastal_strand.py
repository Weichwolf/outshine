from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.coastal_strand import PALM_STRAND, SHRUB_STRAND, coastal_strand
from outshine.vegetation.plants.cocos import nucifera
from outshine.vegetation.plants.scaevola import taccada
from outshine.vegetation.species_catalog import load_species_catalog


def plane(west, south, east, north):
    points = np.array(
        [[west, south, 2], [east, south, 2], [east, north, 2], [west, north, 2]]
    )
    return points, np.array([[0, 1, 2], [0, 2, 3]])


class CoastalStrandTest(TestCase):
    def test_catalogue_retains_native_shrub_and_introduced_coconut(self):
        catalogue = load_species_catalog()
        self.assertEqual(catalogue.aliases["Scaevola sericea"], taccada.TAXON_ID)
        self.assertIn(taccada.TAXON_ID, catalogue.candidate_ids(("SEY",)))
        self.assertIn(
            nucifera.TAXON_ID, catalogue.candidate_ids(("SEY",), introduced=True)
        )
        for taxon, profile in (
            (nucifera.TAXON_ID, nucifera.PROFILE),
            (taccada.TAXON_ID, taccada.PROFILE),
        ):
            self.assertEqual(catalogue.records[taxon]["recipe_id"], profile)

    def test_strand_respects_solved_path_rocks_and_water(self):
        metres = np.array([111000.0, 111000.0])
        shore = shapely.box(-22, -10, 22, 12)
        coordinates = shapely.transform(shore, lambda xy: xy / metres)
        atlas = SimpleNamespace(
            species=load_species_catalog(),
            coastal_strands=lambda extent: [
                (PALM_STRAND, coordinates),
                (SHRUB_STRAND, coordinates),
            ],
        )
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=metres, features=[])
        ground = {
            "sand": plane(-22, -10, 22, 12),
            "unpaved path": plane(-0.6, -10, 0.6, 12),
        }
        rock = shapely.box(7, -2, 11, 2)
        water = SimpleNamespace(footprint=shapely.box(-22, -14, 22, -6))
        sites = np.array([[-8, 0], [0, 0], [8, 0], [16, 0], [-10, -6.5]], dtype=float)
        marks = np.tile([0.19, 0.12, 0.10], (len(sites), 1))
        with patch(
            "outshine.vegetation.coastal_strand.strand_sites",
            return_value=(sites, marks, 45),
        ):
            planted = coastal_strand(
                atlas, source, ground, np.zeros(2), 2228, (water,), rock
            )
        for profile in (nucifera.PROFILE, taccada.PROFILE):
            anchors = np.concatenate(
                [rows for name, _, _, rows in planted.batches if name == profile]
            )
            np.testing.assert_array_equal(anchors[:, :2], [[-8, 0], [16, 0]])
            self.assertTrue((abs(anchors[:, 2] - 2) <= 0.031).all())
        self.assertTrue(planted.replaced_woodland.covers(shapely.Point(-8, 0)))
        self.assertFalse(planted.replaced_woodland.covers(shapely.Point(30, 0)))
