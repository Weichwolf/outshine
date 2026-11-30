import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.mountain_birch import (
    ROOT_SINK_M,
    birch_mask,
    birch_sites,
    field_geometry,
    rooted_birch_stems,
)
from outshine.vegetation.plants.betula.pubescens import (
    BIRCH_BARK,
    BIRCH_LEAVES,
    LEADERS,
    birch_crown,
    birch_geometry,
    birch_leaders,
)


class MountainBirchTest(unittest.TestCase):
    def test_mask_intersects_birch_region_with_observed_woodland(self):
        source = SimpleNamespace(lon=18, lat=68, metres=np.array([41_700, 111_132]))
        atlas = SimpleNamespace(
            land_cells=lambda latitude, longitude: (
                np.array([10, 30, 10, 0]),
                np.array([780, 780, 777, 780]),
            )
        )
        np.testing.assert_array_equal(
            birch_mask(atlas, source, np.zeros((4, 2))), [True, False, False, False]
        )

    def test_stand_centres_leave_room_for_the_rootstock_at_a_path(self):
        source = SimpleNamespace(lon=18, lat=68, metres=np.array([41_700, 111_132]))
        domain = shapely.box(-30, -30, 30, 30).difference(shapely.box(-1, -30, 1, 30))
        positions = np.array([[-8, 0], [0, 0], [1.3, 0], [4, 0], [11, 0]])
        marks = np.tile((0.1, 0.4, 0.08), (len(positions), 1))
        with patch(
            "outshine.vegetation.mountain_birch.tile_sites",
            side_effect=lambda *args, **kwargs: iter([(positions, marks)]),
        ):
            xy, _ = birch_sites(source, domain, 25, 42, lambda xy: xy[:, 0] < 7, ())
        np.testing.assert_array_equal(xy, positions[[0, 3]])

    def test_coarse_forms_retain_each_leader_and_approximate_crown_height(self):
        for form, leaders in enumerate(LEADERS):
            with self.subTest(form=form):
                self.assertEqual(len(list(birch_leaders(form, False))), leaders)
                template = birch_geometry(form, False)
                crown = birch_crown(form)
                self.assertEqual(len(crown[BIRCH_BARK][1]), leaders * 50)
                self.assertLess(len(crown[BIRCH_LEAVES][1]), 360)
                full_height = template[BIRCH_LEAVES][0][:, 2].max()
                proxy_height = np.asarray(crown[BIRCH_LEAVES][0])[:, 2].max()
                self.assertLess(abs(full_height - proxy_height), 0.12)

    def test_visible_rootstock_adapts_to_grade_and_leaves_the_crown_fixed(self):
        points, faces = birch_geometry(0, True)[BIRCH_BARK]
        poses = np.array([[0, 0, -ROOT_SINK_M, 0, 1]])
        rooted, topology = rooted_birch_stems(
            (points, faces), poses, lambda xy: 0.42 * xy[:, 0]
        )
        np.testing.assert_array_equal(topology, faces)
        np.testing.assert_allclose(rooted[:, :2], points[:, :2])
        high = points[:, 2] >= 0.84
        np.testing.assert_allclose(rooted[high, 2], points[high, 2] - ROOT_SINK_M)
        low = points[:, 2] < 0.0
        np.testing.assert_allclose(
            rooted[low, 2], points[low, 2] - ROOT_SINK_M + 0.42 * points[low, 0]
        )

    def test_field_layer_has_stem_contacts_and_low_variant_envelopes(self):
        for species in range(3):
            for detail in (False, True):
                with self.subTest(species=species, detail=detail):
                    points, _ = field_geometry(species, 0, detail)
                    self.assertAlmostEqual(points[:, 2].min(), 0, delta=0.001)
                    self.assertLess(points[:, 2].max(), 0.34)
                    self.assertLess(np.linalg.norm(points[:, :2], axis=1).max(), 0.43)
