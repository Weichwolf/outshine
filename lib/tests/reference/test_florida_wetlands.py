import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.florida_wetlands import GLADES_MARSH, glades_batches


class FloridaWetlandsTest(unittest.TestCase):
    def test_mapped_tufts_follow_ground_and_leave_routes_and_open_water_clear(self):
        atlas = SimpleNamespace(
            evidence_windows=lambda *args: [(-1, -1, 1, 1)],
            observed_cells=lambda lat, lon: (np.where(lon < 6, 1, 2), None),
            observation_mask=lambda indices, codes: (indices == 1)
            if codes == GLADES_MARSH
            else np.zeros_like(indices, dtype=bool),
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
                glades_batches(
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
