import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.stair_landing_grades import (
    fit_landing_grades,
    landing_grade_breaks,
    landing_junctions,
)
from outshine.architecture.transport.stairs import StairPort


class LandingGradesTest(unittest.TestCase):
    def test_grade_samples_follow_walk_width_and_skip_remote_contours(self):
        for width in (1.8, 3.2):
            axis = shapely.LineString([(-2, 0), (2, 0)])
            walks = shapely.union_all(
                [shapely.box(-20, y - width / 2, 20, y + width / 2) for y in (0, 100)]
            )
            sides = shapely.MultiLineString(
                [[(-20, y), (20, y)] for y in (-width / 2, width / 2, 100 + width / 2)]
            )
            samples = list(landing_grade_breaks([(axis, width, 0)], walks, sides))
            self.assertEqual(len(samples), 2)
            np.testing.assert_allclose(
                abs(shapely.get_coordinates(samples)[:, 1]), width / 4
            )

    def test_transverse_walk_keeps_the_stair_and_surroundings_fixed(self):
        # Overlaying a skew apron can leave a micron-wide strip in the walk.
        stations = np.insert(np.arange(-7.0, 8.0), 6, -2 + 1e-6)
        xy = np.stack(
            np.meshgrid(stations, np.arange(-4, 5), indexing="ij"), -1
        ).reshape(-1, 2)
        points = np.c_[xy, np.full(len(xy), 0.035)]
        cells = np.arange(len(xy)).reshape(len(stations), 9)[:-1, :-1].ravel()
        faces = (cells[:, None] + [0, 9, 10, 10, 1, 0]).reshape(-1, 3)
        x, y = xy[faces].mean(axis=1).T
        top = (abs(x) < 1) & (y > 0) & (y < 3)
        walk = (abs(y) < 1) & ~top
        parts = [
            ("ground", points, faces[~(walk | top)]),
            ("sidewalk", points, faces[walk]),
            (1, points, faces[top]),
        ]
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        path = shapely.LineString([(-7, 0), (7, 0)])

        def fit(level):
            port = StairPort((0, 0), np.array([[-0.9, 0], [0.9, 0]]), level)
            stairs = [SimpleNamespace(ports=(port,))]
            return list(
                fit_landing_grades(
                    iter(parts),
                    list(landing_junctions(stairs, [(path, tags)], shapely.Polygon())),
                    {1: (level, "sidewalk")},
                    graded={},
                )
            )

        ground, pavement, tread = fit(0)
        strip = pavement[1].reshape(len(stations), 9, 3)[5:7, 3:6]
        np.testing.assert_array_equal(strip[0, :, 2], strip[1, :, 2])
        np.testing.assert_allclose(strip[1, :, 0] - strip[0, :, 0], 1e-6)
        shared = np.intersect1d(pavement[2], tread[2])
        for _, vertices, _ in (pavement, tread):
            np.testing.assert_allclose(vertices[shared, 2], 0, atol=1e-8)
        boundary = np.intersect1d(ground[2], pavement[2])
        np.testing.assert_array_equal(ground[1][boundary], pavement[1][boundary])
        np.testing.assert_array_equal(
            ground[1][abs(xy[:, 1]) == 4], points[abs(xy[:, 1]) == 4]
        )
        self.assertTrue(np.all(points[:, 2] == 0.035))
        for _, vertices, _ in fit(2):
            self.assertIs(vertices, points)
