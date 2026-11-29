import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.terrain.native_tracks import MONGOLIAN_MANCHURIAN_GRASSLAND, native_tracks
from outshine.vegetation.open_cover import PATAGONIAN, RegionalOpenCover, mesh_footprint
from outshine.vegetation.plant_sites import scatter_mesh
from shapely.geometry import LineString, box


def slope(lower, upper):
    xy = np.asarray(((lower, -8), (upper, -8), (upper, 8), (lower, 8)))
    return np.column_stack((xy, xy @ [0.12, 0.04])), np.array(((0, 1, 2), (0, 2, 3)))


class RegionalOpenCoverTest(unittest.TestCase):
    def test_footprint_clearance_ignores_roundoff_gaps_between_ground_triangles(self):
        left, left_faces = slope(-8, 0)
        right, right_faces = slope(2e-8, 8)
        ground = mesh_footprint(
            (np.vstack((left, right)), np.vstack((left_faces, right_faces + 4)))
        )
        point = shapely.Point(0, 0)
        self.assertTrue(ground.contains(point))
        self.assertEqual(ground.boundary.distance(point), 8)

    def test_steppe_regrows_between_wheel_tracks_on_the_solved_road(self):
        source = SimpleNamespace(
            lon=105.899,
            lat=47.738,
            metres=np.array([74700, 111132]),
            features=[],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.full(len(lat), 30),
                np.full(len(lat), MONGOLIAN_MANCHURIAN_GRASSLAND),
            )
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 9, 6, tzinfo=UTC))
        tracks = native_tracks(
            [
                (
                    LineString([(0, -8), (0, 8)]),
                    {"class": "service", "surface": "unpaved"},
                )
            ],
            box(-1.7, -8, 1.7, 8),
        )

        class Meshes(dict):
            native_tracks = tracks

        surfaces = Meshes({"ground": slope(-8, 8), "unpaved road": slope(-1.7, 1.7)})
        points = np.array([[0, 0], [-0.79, 0], [0.79, 0], [-4, 0], [0, 7.8], [0, 3]])
        marks = np.zeros((len(points), 3))
        with (
            patch(
                "outshine.vegetation.open_cover.tile_sites",
                return_value=iter([(points, marks)]),
            ),
            patch(
                "outshine.vegetation.open_cover.track_pressure",
                side_effect=lambda source, xy, seed: np.where(xy[:, 1] == 3, 1, 0),
            ),
            patch(
                "outshine.vegetation.open_cover.scatter_mesh", wraps=scatter_mesh
            ) as scatter,
        ):
            batches = list(cover.batches(surfaces, np.array([0, 0, 1.7]), 2083))
        self.assertEqual([name for name, *_ in batches], ["steppe straw blades"])
        np.testing.assert_allclose(
            scatter.call_args.args[1], [[0, 0, 0], [-4, 0, -0.48]]
        )
        leaves = shapely.points(batches[0][1][:, :2])
        self.assertFalse(shapely.intersects(tracks.tyres.buffer(0.38), leaves).any())
        transect = [[0, 0], [0.47, 0], [0.79, 0], [1.7, 0]]
        light = tracks.vegetation_blend(transect, np.zeros(4))
        heavy = tracks.vegetation_blend(transect, np.ones(4))
        self.assertEqual(light[0], -1)
        self.assertEqual(heavy[0], 0)
        self.assertLess(light[1], 0)
        self.assertGreater(heavy[1], 0.5)
        np.testing.assert_allclose((light[2], heavy[2]), (1, 1))
        self.assertEqual(light[3], -1)
        self.assertEqual(heavy[3], -1)

    def test_steppe_requires_mapped_potential_community_and_open_observed_cover(self):
        source = SimpleNamespace(
            lon=-72.8,
            lat=-50.98,
            metres=np.array([70000, 111000]),
            features=[("water", box(1, -1, 3, 1), {})],
        )
        atlas = SimpleNamespace(
            community_indices={"CHL-2017:P70": 1},
            land_cells=lambda lat, lon: (
                np.array([60, 60, 60, 10]),
                np.full(len(lat), 561),
            ),
            community_mask=lambda lat, lon, codes: lon > -72.8001,
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 12, 29, tzinfo=UTC))
        xy = np.array([[-14.0, 0.0], [2.0, 0.0], [4.0, 0.0], [6.0, 0.0]])
        np.testing.assert_array_equal(cover.classify(xy), [0, 0, PATAGONIAN, 0])

    def test_tufts_root_on_the_grade_and_respect_reserved_and_mapped_areas(self):
        source = SimpleNamespace(
            lon=35.0,
            lat=-2.0,
            metres=np.array([111000, 111000]),
            features=[("building", box(5, -2, 7, 2), {})],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.full(len(lat), 30), np.full(len(lat), 57))
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 8, 12, tzinfo=UTC))
        ground = slope(-8, 0.7)
        grass = slope(0.7, 8)
        road = slope(-1, 1)
        points = np.array([[-4, 0], [0, 0], [4, 0], [6, 0]], dtype=float)
        marks = np.zeros((len(points), 3))
        with (
            patch(
                "outshine.vegetation.open_cover.tile_sites",
                return_value=iter([(points, marks)]),
            ),
            patch(
                "outshine.vegetation.open_cover.scatter_mesh", wraps=scatter_mesh
            ) as scatter,
        ):
            batches = list(
                cover.batches(
                    {"ground": ground, "grass": grass, "road": road},
                    np.array([0, 0, 1.7]),
                    2083,
                )
            )
        self.assertEqual([name for name, *_ in batches], ["savanna straw blades"])
        np.testing.assert_allclose(
            scatter.call_args.args[1], [[-4, 0, -0.48], [4, 0, 0.48]]
        )
        footprint = box(-8, -8, -1, 8).union(box(1, -8, 8, 8))
        self.assertTrue(
            shapely.covers(footprint, shapely.points(batches[0][1][:, :2])).all()
        )
