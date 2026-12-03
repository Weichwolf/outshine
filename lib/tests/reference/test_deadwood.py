import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.materials.deadwood import FRACTURE_WOOD, REMNANT_BARK, WEATHERED_WOOD
from outshine.vegetation.deadwood import ROOT_BURIAL_M, deadwood_batches
from outshine.vegetation.fallen_wood import LOD_SIDES, fitted_log, supported_axis


class DeadwoodTest(unittest.TestCase):
    def test_fallen_log_spans_supported_slope_and_keeps_full_route_clear(self):
        def height(xy):
            return 2 + 0.28 * xy[:, 0] - 0.17 * xy[:, 1]

        domain = shapely.box(-16, -16, 16, 16).difference(shapely.box(-1, -16, 1, 16))
        result = fitted_log(height, domain, np.array([8, 0]), np.pi / 2, 9, 0.39, 62)
        self.assertIsNotNone(result)
        footprint, vertices, materials = result
        self.assertTrue(domain.covers(footprint))
        self.assertEqual(len(materials[-1][1]), 2 * LOD_SIDES)
        clearance = vertices[:, 2] - height(vertices[:, :2])
        self.assertGreaterEqual(clearance.min(), -0.065)
        self.assertLess(clearance.min(), 0.025)
        self.assertIsNone(fitted_log(height, domain, np.array([4, 0]), np.pi / 2, 9, 0.39, 62))

    def test_rigid_log_rejects_unsupported_ends_on_a_crest(self):
        station = np.arange(-5, 6, dtype=float)
        self.assertIsNone(supported_axis(station, 0.3 - 0.2 * abs(station), 0.25))

    def test_place_only_after_disturbance_and_keep_full_roots_clear(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 100_000))
        extent = shapely.box(-12, -12, 12, 12)
        road = shapely.box(-0.8, -12, 0.8, 12)
        exclusion = shapely.box(-12, -12, 12, -3)
        region = {
            "footprint_lon_lat": np.asarray(extent.exterior.coords) / source.metres,
            "disturbed_on": "1980-05-18",
            "stumps_per_ha": 41,
        }

        def surface(polygon):
            xy = np.asarray(polygon.exterior.coords)[:4]
            return np.c_[xy, 2 + 0.3 * xy[:, 0]], np.array([[0, 1, 2], [0, 2, 3]])

        surfaces = {"ground": surface(extent), "unpaved path": surface(road)}
        xy = np.array([[4, 5], [1.35, 4], [0, 2], [8, -6]])
        marks = np.array([[0.88, 0.22, 0.74], [0.91, 0.1, 0.68], [0.68, 0.5, 0.5],
                          [0.35, 0.32, 0.51]])

        def sites(*args, footprint, **kwargs):
            inside = shapely.contains_xy(footprint, *xy.T)
            return [(xy[inside], marks[inside])]

        with patch("outshine.vegetation.deadwood.tile_sites", side_effect=sites) as tiles:
            early = deadwood_batches((region,), source, surfaces, exclusion, datetime(1979, 7, 1), 32)
            self.assertEqual(list(early), [])
            tiles.assert_not_called()
            ((_, group, meshes, _),) = deadwood_batches(
                (region,), source, surfaces, exclusion, datetime(2016, 7, 1), 32,
            )

        self.assertIsNone(group)
        self.assertEqual(set(meshes), {FRACTURE_WOOD, REMNANT_BARK, WEATHERED_WOOD})
        points = np.concatenate([vertices for vertices, _ in meshes.values()])
        above_grade = points[:, 2] - (2 + 0.3 * points[:, 0])
        self.assertAlmostEqual(above_grade.min(), -ROOT_BURIAL_M, places=6)
        self.assertGreater(points[:, 0].min(), 2.5)
        self.assertGreater(points[:, 1].min(), 3.5)
        tips = np.asarray(meshes[FRACTURE_WOOD][0])
        self.assertGreater(np.ptp(tips[:, 2]), 0.21)
