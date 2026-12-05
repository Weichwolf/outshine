import unittest
from functools import partial
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.geometry.geodesy import local_metric, metres_at
from outshine.terrain.granite_corestones import GRANITE_CORESTONES, granite_corestones


class GraniteCorestonesTest(unittest.TestCase):
    def test_fitted_granite_respects_route_water_and_camera_origin(self):
        longitude, latitude = -3.7, 48.35
        origin = np.array([longitude, latitude])
        metres = metres_at(latitude)
        observed = shapely.MultiPolygon([
            shapely.box(-11, 2, -6, 5),  # Land beside the path.
            shapely.box(-2, 3, 2, 6),    # Overlaps the fitted path.
            shapely.box(7, 2, 12, 6),    # Overlaps fitted water.
        ])
        observed = shapely.transform(observed, lambda xy: origin + xy / metres)
        atlas = SimpleNamespace(
            rock_outcrops=lambda domain: [(GRANITE_CORESTONES, observed)],
            recorded_trees=lambda bounds: (),
        )
        corners = np.array([[-20., -20.], [20., -20.], [20., 20.], [-20., 20.]])
        path = np.array([[-1.2, -20.], [1.2, -20.], [1.2, 20.], [-1.2, 20.]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        water = shapely.box(6., 0., 14., 8.)
        fields = []
        for geodetic_origin in (origin, origin + [0.0001, -0.0001]):
            local_metres = metres_at(geodetic_origin[1])
            metric = partial(local_metric, origin=geodetic_origin, metres=local_metres)
            source = SimpleNamespace(
                lon=geodetic_origin[0], lat=geodetic_origin[1], metres=local_metres,
                metric=metric, features=[],
            )

            def project(points, metric=metric):
                return metric(*(origin + points / metres).T)

            def mesh(points, project=project):
                return np.column_stack((project(points), 0.09 * points[:, 0])), faces

            protected = shapely.transform(water, project)
            field = granite_corestones(
                atlas, source, {"ground": mesh(corners), "unpaved path": mesh(path)},
                np.zeros(2), 19, exclusion=protected,
            )
            block, = field.blocks
            self.assertGreaterEqual(
                field.footprints.distance(shapely.Polygon(project(path))), 0.28,
            )
            self.assertFalse(field.footprints.intersects(protected))
            vertices, triangles = field.mesh
            geodetic = geodetic_origin + vertices[:, :2] / local_metres
            relief = vertices[:, 2] - 0.09 * (geodetic[:, 0] - longitude) * metres[0]
            self.assertLess(relief.min(), -0.01)
            self.assertGreater(relief.max(), 1.0)
            edges = triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
            _, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
            np.testing.assert_array_equal(counts, 2)
            fields.append((block, geodetic, vertices[:, 2], triangles))
        (a, xy_a, z_a, f_a), (b, xy_b, z_b, f_b) = fields
        self.assertEqual(a.identifier, b.identifier)
        np.testing.assert_allclose(xy_a, xy_b, atol=1e-12, rtol=0)
        np.testing.assert_allclose(z_a, z_b, atol=1e-8, rtol=0)
        np.testing.assert_array_equal(f_a, f_b)
