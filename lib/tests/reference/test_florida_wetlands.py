import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.florida_wetlands import GLADES_MARSH, wetland_graminoids
from outshine.vegetation.plants.taxodium.distichum import (
    BARK,
    FOLIAGE,
    bald_cypress,
    fluted_bole,
    foliage_in_season,
)


class FloridaWetlandsTest(unittest.TestCase):
    def test_mapped_tufts_follow_ground_and_leave_routes_and_open_water_clear(self):
        atlas = SimpleNamespace(
            evidence_windows=lambda *args: [(-1, -1, 1, 1)],
            observed_cells=lambda lat, lon: (np.where(lon < 6, 1, 2), None),
            observation_mask=lambda indices, codes: (
                (indices == 1)
                if codes == GLADES_MARSH
                else np.zeros_like(indices, dtype=bool)
            ),
        )
        water = shapely.box(3, -1, 5, 1)
        road = shapely.box(-1, -1, 1, 1)
        cover = SimpleNamespace(
            atlas=atlas,
            source=SimpleNamespace(lon=0, lat=0, metres=np.array([100_000, 111_000])),
            coordinates=lambda xy: xy.T,
            overrides=(("water", water),),
            exclusion=None,
            month=2,
        )
        ground = np.array(((-8, -3, -0.8), (9, -3, 0.9), (9, 3, 0.9), (-8, 3, -0.8)))
        path = np.array(((-1, -1, -0.1), (1, -1, 0.1), (1, 1, 0.1), (-1, 1, -0.1)))
        triangles = np.array(((0, 1, 2), (0, 2, 3)))
        sites = np.array(((-4, 0), (0, 0), (4, 0), (7, 0)))
        marks = np.tile((0.21, 0.14, 0.0), (len(sites), 1))
        with patch(
            "outshine.vegetation.florida_wetlands.tile_sites",
            return_value=[(sites, marks)],
        ):
            batches = list(
                wetland_graminoids(
                    cover,
                    {"ground": (ground, triangles), "sidewalk": (path, triangles)},
                    np.array([0, 0, 1.7]),
                    2083,
                )
            )
        self.assertEqual(len(batches), 1)
        _, vertices, _ = batches[0]
        self.assertTrue((-5 < vertices[:, 0]).all())
        self.assertTrue((vertices[:, 0] < -3).all())
        self.assertFalse(shapely.intersects_xy(road | water, *vertices[:, :2].T).any())
        self.assertLess(vertices[:, 2].min(), -0.4)
        self.assertGreater(vertices[:, 2].min(), -0.45)

    def test_cypress_bole_flares_and_carries_the_same_scaffold_in_both_seasons(self):
        bole, t, centre = fluted_bole(1, True, np.random.default_rng(11))
        rings = bole["vertices"][:-2].reshape(len(t), -1, 3)
        radii = np.linalg.norm(rings[:, :, :2] - centre[:, None, :2], axis=2)
        breast_height = np.argmin(np.abs(centre[:, 2] - 1.3))
        self.assertGreater(radii[0].max(), 1.65 * radii[breast_height].max())
        self.assertGreater(np.ptp(radii[0]), 0.30)
        self.assertFalse(foliage_in_season(2))
        self.assertTrue(foliage_in_season(7))
        winter, dormant_reach = bald_cypress(1, True, leaf_on=False)
        summer, leafy_reach = bald_cypress(1, True, leaf_on=True)
        self.assertEqual(dormant_reach, leafy_reach)
        self.assertNotIn(FOLIAGE, winter)
        self.assertIn(FOLIAGE, summer)
        for before, after in zip(winter[BARK], summer[BARK], strict=True):
            np.testing.assert_array_equal(before, after)

    def test_all_cypress_crowns_fit_their_season_independent_reservations(self):
        for variant in range(4):
            for detailed in (False, True):
                products, reservation = bald_cypress(variant, detailed, leaf_on=True)
                for vertices, _ in products.values():
                    reach = np.linalg.norm(vertices[:, :2], axis=1).max()
                    self.assertLessEqual(reach, reservation)
