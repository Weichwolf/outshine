import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.water.frame import inverse_frame
from outshine.water.ocean_horizon import (
    connected_ocean_faces,
    ocean_extension,
    ocean_horizon,
)
from outshine.water.water_surface import WaterBody


class OceanHorizonTest(unittest.TestCase):
    def test_no_inferred_horizon_for_inland_water(self):
        faces = np.array([[0, 1, 2]])
        body = WaterBody(shapely.box(0, 0, 1, 1), 0.0, water_class="lake")
        terrain, horizon, extension = ocean_horizon(
            None,
            None,
            faces,
            None,
            (body,),
            shapely.Polygon(),
        )
        self.assertIs(terrain, faces)
        self.assertIsNone(horizon)
        self.assertIsNone(extension)

    def test_ocean_continues_by_shared_edge_and_respects_mapped_dry_land(self):
        # The triangles progress eastward. The final triangle only touches at a point.
        vertices = np.array(
            [
                [0, 0, 0],
                [1, 0, 0],
                [0, 1, 0],
                [1, 1, 0],
                [2, 0, 0],
                [2, 1, 0],
                [3, 1, 0],
                [3, 2, 0],
            ]
        )
        faces = np.array([[0, 1, 2], [1, 3, 2], [1, 4, 3], [3, 4, 5], [5, 6, 7]])
        ocean = shapely.box(0, 0, 0.45, 0.45)
        elevations = np.zeros(len(vertices))
        np.testing.assert_array_equal(
            connected_ocean_faces(vertices, faces, elevations, ocean, ocean),
            [True, True, True, True, False],
        )
        cover = ocean.union(shapely.box(0.5, 0.5, 0.9, 0.9))
        np.testing.assert_array_equal(
            connected_ocean_faces(vertices, faces, elevations, ocean, cover),
            [True, False, False, False, False],
        )
        elevations[3] = 0.25
        np.testing.assert_array_equal(
            connected_ocean_faces(vertices, faces, elevations, ocean, ocean),
            [True, False, False, False, False],
        )

    def test_far_water_preserves_the_join_and_curves_across_the_dateline(self):
        source = SimpleNamespace(lon=179.999, lat=22.0, datum=1250.0)
        boundary = np.array(
            [
                [-100000, -100000, -2800],
                [100000, -100000, -2800],
                [100000, 100000, -2800],
                [-100000, 100000, -2800],
            ]
        )
        flags = np.array([False, False, True, False])
        vertices, faces = ocean_extension(source, boundary, flags, level=-1249.5)
        np.testing.assert_array_equal(vertices[:4], boundary)
        self.assertEqual(set(np.unique(faces % 4)), {2, 3})
        self.assertGreater(np.max(vertices[:, 1]), 240000)
        self.assertLess(vertices[-1, 2], -9000)
        relative = vertices[4:] + [0, 0, source.datum]
        geographic, height, _ = inverse_frame((source.lon, source.lat), relative)
        self.assertTrue(np.any(geographic[:, 0] < -175))
        np.testing.assert_allclose(height, 0.5, atol=2e-7)
