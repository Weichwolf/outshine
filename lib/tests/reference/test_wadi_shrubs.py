import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.vegetation.open_cover import RegionalOpenCover
from outshine.vegetation.plants.haloxylon.persicum import SAXAUL_PROFILE, SAXAUL_TAXON
from outshine.vegetation.wadi_shrubs import WADI_SHRUBS, wadi_shrubs
from shapely import box


class WadiShrubTests(unittest.TestCase):
    def test_stem_geometry_preserves_each_crown_scale_at_distance(self):
        for plant in WADI_SHRUBS:
            with self.subTest(profile=plant.profile):
                coarse, coarse_radius = plant.geometry(1, False)
                fine, fine_radius = plant.geometry(1, True)
                self.assertEqual(coarse.keys(), fine.keys())
                self.assertAlmostEqual(coarse_radius / fine_radius, 1, delta=0.15)
                for name, (vertices, faces) in fine.items():
                    self.assertTrue(np.isfinite(vertices).all())
                    self.assertGreater(len(faces), len(coarse[name][1]))
                    self.assertGreater(len(vertices), int(faces.max()))

    def test_candidates_require_sand_native_cover_and_solved_route_clearance(self):
        points = np.array(
            ((-3, 0), (-2.27, 3), (-1, 0), (3, 0), (5, 0), (7, 0), (9, 0))
        )
        marks = np.zeros((len(points), 3))
        source = SimpleNamespace(
            lon=35.413,
            lat=29.558,
            metres=np.ones(2),
            height=lambda xy: np.where(xy[:, 0] > 8, xy[:, 0], 0),
            features=[
                ("landcover", box(-12, -8, 12, 8), {"class": "sand"}),
                ("building", box(2, -1, 4, 1), {}),
            ],
        )
        atlas = SimpleNamespace(
            species=SimpleNamespace(records={SAXAUL_TAXON: {}}),
            native_mask=lambda lat, lon, taxon: ~np.isclose(lon - source.lon, 5),
            land_cells=lambda lat, lon: (
                np.full(len(lat), 60, dtype=np.uint8),
                np.full(len(lat), 837, dtype=np.uint16),
            ),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2009, 11, 11, tzinfo=UTC))
        ground = np.array(((-12, -8, 2), (12, -8, 2), (12, 8, 2), (-12, 8, 2)))
        road = np.array(((-2, -8, 2), (1, -8, 2), (1, 8, 2), (-2, 8, 2)))
        triangles = np.array(((0, 1, 2), (0, 2, 3)))
        surfaces = {"ground": (ground, triangles), "unpaved road": (road, triangles)}
        with patch(
            "outshine.vegetation.wadi_shrubs.tile_sites",
            return_value=((points, marks),),
        ):
            rooted = list(
                wadi_shrubs(cover, surfaces, box(-8, -8, 8, 8), np.zeros(2), 2083)
            )
        self.assertEqual([name for name, *_ in rooted], [SAXAUL_PROFILE])
        poses = rooted[0][-1]
        np.testing.assert_allclose(
            poses[:, :3], [[-3, 0, 2 - 0.029], [-2.27, 3, 2 - 0.029]]
        )
        self.assertLess(poses[1, 4], poses[0, 4])
