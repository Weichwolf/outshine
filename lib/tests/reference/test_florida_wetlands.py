import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.fallen_branches import fallen_branches
from outshine.vegetation.florida_wetlands import GLADES_MARSH, wetland_graminoids
from outshine.vegetation.plants.taxodium.distichum import (
    BARK,
    FOLIAGE,
    bald_cypress,
    dwarf_pond_cypress,
    fluted_bole,
    foliage_in_season,
)


class FloridaWetlandsTest(unittest.TestCase):
    def test_fallen_branches_follow_the_ground_and_clear_the_whole_route_margin(self):
        cover = SimpleNamespace(
            source=SimpleNamespace(lon=0, lat=0, metres=np.array([100_000, 111_000])),
            exclusion=None,
        )
        slope = np.array([0.09, 0.03])
        ground_xy = np.array(((-8, -3), (8, -3), (8, 3), (-8, 3)))
        road_xy = np.array(((-1, -1), (1, -1), (1, 1), (-1, 1)))
        triangles = np.array(((0, 1, 2), (0, 2, 3)))
        surfaces = {
            "ground": (np.column_stack((ground_xy, ground_xy @ slope)), triangles),
            "sidewalk": (np.column_stack((road_xy, road_xy @ slope)), triangles),
        }
        sites = np.array(((-4.0, 0), (-1.2, 0), (0.0, 0), (4.0, 0)))
        marks = np.tile((0.8, 0.04, 0.0), (len(sites), 1))
        with patch(
            "outshine.vegetation.fallen_branches.tile_sites",
            return_value=[(sites, marks)],
        ):
            products = list(
                fallen_branches(
                    cover,
                    surfaces,
                    np.array([0, 0, 1.7]),
                    2083,
                    eligible=lambda xy: xy[:, 0] < 2,
                    materials=("ground",),
                )
            )
        self.assertEqual(len(products), 1)
        _, vertices, _ = products[0]
        self.assertTrue(((vertices[:, 0] < -3.5) & (vertices[:, 0] > -4.5)).all())
        relative = vertices[:, 2] - vertices[:, :2] @ slope
        self.assertLess(relative.min(), 0.003)
        self.assertGreater(relative.min(), -0.020)
        self.assertTrue((relative < 0.075).all())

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
                for recipe in (bald_cypress, dwarf_pond_cypress):
                    winter, dormant_reach = recipe(variant, detailed, leaf_on=False)
                    summer, leafy_reach = recipe(variant, detailed, leaf_on=True)
                    self.assertEqual(dormant_reach, leafy_reach)
                    self.assertNotIn(FOLIAGE, winter)
                    self.assertIn(FOLIAGE, summer)
                    for before, after in zip(winter[BARK], summer[BARK], strict=True):
                        np.testing.assert_array_equal(before, after)
                    for vertices, _ in summer.values():
                        reach = np.linalg.norm(vertices[:, :2], axis=1).max()
                        self.assertLessEqual(reach, leafy_reach)

    def test_dwarf_pond_cypress_keeps_a_buttress_on_a_narrow_stem(self):
        for variant in range(4):
            bole, t, axis = fluted_bole(
                variant, True, np.random.default_rng(0x2633 + 163 * variant), dwarf=True
            )
            rings = bole["vertices"][:-2].reshape(len(t), -1, 3)
            radii = np.linalg.norm(rings[:, :, :2] - axis[:, None, :2], axis=2)
            breast_height = np.argmin(abs(axis[:, 2] - 1.3))
            self.assertLess(2 * radii[breast_height].max(), 0.102)
            self.assertGreater(radii[0].max(), 3 * radii[breast_height].max())
            winter, _ = dwarf_pond_cypress(variant, True, leaf_on=False)
            self.assertLess(winter[BARK][0][:, 2].max(), 3.66)
